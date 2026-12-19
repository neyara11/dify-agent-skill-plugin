"""
Skill-based Agent Strategy

Implements an agent strategy that uses interface-provided skills, external
tools, optional model-driven skill loading and retries for transient LLM
failures.
"""

import json
import re
import time
import traceback
from typing import Any, Dict, Generator, List, Literal, Tuple

from pydantic import BaseModel, Field, field_validator

from dify_plugin.entities.agent import AgentInvokeMessage
from dify_plugin.entities.model.llm import LLMModelConfig
from dify_plugin.entities.model.message import (
    AssistantPromptMessage,
    PromptMessage,
    PromptMessageTool,
    SystemPromptMessage,
    ToolPromptMessage,
    UserPromptMessage,
)
from dify_plugin.entities.tool import ToolInvokeMessage, ToolProviderType
from dify_plugin.interfaces.agent import AgentModelConfig, AgentStrategy, ToolEntity

from skills import SkillRegistry
from strategies.retries import (
    MAX_TOTAL_RETRY_WAIT_SECONDS,
    compute_retry_delay,
    is_retryable_error,
)
from strategies.streaming import ThinkTagFilter, extract_text_content, extract_tool_result_text


LOAD_SKILL_TOOL = "load_skill"
EXPLICIT_SKILL_PATTERN = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9_.-]*)(?=\s|$)")


class SkillAgentParams(BaseModel):
    """Parameters for the skill-based agent strategy."""

    model: AgentModelConfig
    tools: list[ToolEntity] | None = None
    query: str
    custom_skills: str = ""
    skill_selection_mode: Literal["keyword", "auto"] = "keyword"
    pinned_skills: str = ""
    debug_mode: bool = False
    show_reasoning: bool = True
    retry_on_failure: bool = True
    max_retries: int = Field(default=3, ge=0, le=10)
    retry_interval_ms: int = Field(default=1000, ge=100, le=30000)
    maximum_iterations: int = Field(default=100, ge=1, le=100)

    @field_validator("custom_skills", "pinned_skills", mode="before")
    @classmethod
    def empty_if_none(cls, value):
        return "" if value is None else value

    @field_validator("skill_selection_mode", mode="before")
    @classmethod
    def normalize_selection_mode(cls, value):
        if value is None or str(value).strip() == "":
            return "keyword"
        return str(value).strip().lower()


class SkillAgentAgentStrategy(AgentStrategy):
    """Agent strategy with skills, tools, model-chosen skills and LLM retries."""

    BASE_SYSTEM_PROMPT = """You are an intelligent assistant with specialized skills.

Follow the instructions from active skills while maintaining a helpful and professional tone.

When using tools:
1. Analyze the task and determine which tools are needed
2. Call tools with appropriate parameters
3. Process tool results and incorporate them into your response
4. If a tool fails, explain the issue or try an alternative

Always provide clear, actionable responses."""

    def _get_tool_name(self, tool) -> str:
        if isinstance(tool, dict):
            return tool.get("identity", {}).get("name", "") or tool.get("name", "")
        identity = getattr(tool, "identity", None)
        return getattr(identity, "name", "") if identity is not None else ""

    def _get_tool_provider(self, tool) -> str:
        if isinstance(tool, dict):
            return tool.get("identity", {}).get("provider", "") or tool.get("provider", "")
        identity = getattr(tool, "identity", None)
        return getattr(identity, "provider", "") if identity is not None else ""

    @staticmethod
    def _parse_tool_arguments(arguments: Any) -> Dict[str, Any]:
        if arguments is None:
            return {}
        if isinstance(arguments, dict):
            return arguments
        if isinstance(arguments, str):
            if not arguments.strip():
                return {}
            try:
                parsed = json.loads(arguments)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid tool call arguments JSON: {arguments}") from exc
            if isinstance(parsed, dict):
                return parsed
            raise ValueError("Tool call arguments must be a JSON object")
        raise ValueError("Tool call arguments must be a JSON object or JSON string")

    @staticmethod
    def _normalize_tool_calls(raw_calls: List[Any]) -> List[AssistantPromptMessage.ToolCall]:
        normalized = []
        used_ids = set()
        for index, call in enumerate(raw_calls or [], start=1):
            function = getattr(call, "function", None)
            name = getattr(function, "name", "") or ""
            arguments = getattr(function, "arguments", "")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments or {}, ensure_ascii=False)

            base_id = getattr(call, "id", None) or f"call_{index}"
            call_id = base_id
            suffix = 1
            while call_id in used_ids:
                suffix += 1
                call_id = f"{base_id}_{suffix}"
            used_ids.add(call_id)

            normalized.append(
                AssistantPromptMessage.ToolCall(
                    id=call_id,
                    type=getattr(call, "type", None) or "function",
                    function=AssistantPromptMessage.ToolCall.ToolCallFunction(
                        name=str(name),
                        arguments=arguments,
                    ),
                )
            )
        return normalized

    @staticmethod
    def _parse_skill_names(value: str) -> List[str]:
        if not value:
            return []
        return list(dict.fromkeys(name.strip() for name in value.split(",") if name.strip()))

    def _extract_explicit_skills(self, query: str, registry: SkillRegistry) -> Tuple[List[str], str]:
        remaining = query.lstrip()
        names = []
        while remaining.startswith("/"):
            match = EXPLICIT_SKILL_PATTERN.match(remaining)
            if not match:
                break
            name = match.group(1)
            if registry.get(name) is None:
                break
            names.append(name)
            remaining = remaining[match.end():].lstrip()

        names = list(dict.fromkeys(names))
        if names and remaining:
            return names, remaining
        return names, query

    @staticmethod
    def _load_skill_tool_definition() -> PromptMessageTool:
        return PromptMessageTool(
            name=LOAD_SKILL_TOOL,
            description=(
                "Load the full instructions for an available skill by its exact name. "
                "Call again to load another relevant skill when needed."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Exact skill name from the Available Skills catalog",
                    }
                },
                "required": ["name"],
            },
        )

    def _invoke(
        self,
        parameters: Dict[str, Any],
    ) -> Generator[AgentInvokeMessage, None, None]:
        params = SkillAgentParams(**parameters)
        registry = SkillRegistry()

        if params.custom_skills:
            if params.debug_mode:
                yield self.create_text_message(
                    f"🔧 Custom skills parameter received ({len(params.custom_skills)} chars)\n"
                )
            result = registry.register_from_yaml(params.custom_skills)
            if isinstance(result, tuple):
                custom_count, error_msg = result
                if error_msg:
                    yield self.create_text_message(f"⚠️ Custom skills error: {error_msg}\n")
            else:
                custom_count = result

            if custom_count > 0 and params.debug_mode:
                yield self.create_text_message(
                    f"📦 Loaded {custom_count} custom skill(s). All skills now: "
                    f"{', '.join(registry.list_skill_names())}\n"
                )
        elif params.debug_mode:
            yield self.create_text_message("ℹ️ No custom skills parameter provided\n")

        all_skill_names = registry.list_skill_names()
        explicit_skills, effective_query = self._extract_explicit_skills(params.query, registry)
        pinned_skills = self._parse_skill_names(params.pinned_skills)

        active_skills: List[str] = []
        matched_triggers: Dict[str, List[str]] = {}
        setup_warnings: List[str] = []

        def activate_skill(name: str) -> str:
            skill = registry.get(name)
            if skill is None:
                available = ", ".join(registry.list_skill_names()) or "none"
                raise ValueError(f"Unknown skill '{name}'. Available skills: {available}")
            instructions = skill.content or ""
            if not instructions.strip():
                raise ValueError(f"Skill '{name}' has no instructions")
            active_skills.append(name)
            return instructions

        for name in list(dict.fromkeys(pinned_skills + explicit_skills)):
            if name in active_skills:
                continue
            try:
                activate_skill(name)
            except ValueError as exc:
                setup_warnings.append(str(exc))
                if name in explicit_skills:
                    effective_query = params.query

        if setup_warnings:
            yield self.create_text_message(f"⚠️ Skill setup error: {'; '.join(setup_warnings)}\n")

        keyword_activated: List[str] = []
        if params.skill_selection_mode == "keyword" and not explicit_skills:
            matches = registry.match_query(
                effective_query,
            )
            for match in matches:
                name = match.skill.config.name
                if name in active_skills:
                    continue
                try:
                    activate_skill(name)
                except ValueError:
                    break
                matched_triggers[name] = match.matched_triggers
                keyword_activated.append(name)

        catalog = ""
        if params.skill_selection_mode == "auto":
            catalog = registry.get_catalog(exclude=set(active_skills))

        if params.debug_mode:
            if pinned_skills:
                yield self.create_text_message(
                    f"📌 Pinned skills requested: {', '.join(pinned_skills)}\n"
                )
            if explicit_skills:
                yield self.create_text_message(
                    f"⌨️ Explicitly requested skills: {', '.join(explicit_skills)}\n"
                )
            if params.skill_selection_mode == "keyword":
                if keyword_activated:
                    yield self.create_text_message(
                        f"🎯 Activated skills by keywords: {', '.join(keyword_activated)}\n\n"
                    )
                elif not active_skills:
                    yield self.create_text_message(
                        f"ℹ️ No skills matched query: '{effective_query[:100]}...'\n\n"
                    )
            else:
                remaining_count = len([name for name in all_skill_names if name not in active_skills])
                yield self.create_text_message(
                    f"🧭 Skill selection mode: auto. Loaded before start: "
                    f"{', '.join(active_skills) or 'none'}; available to load: {remaining_count}\n"
                )

        system_parts = [self.BASE_SYSTEM_PROMPT]
        if catalog:
            system_parts.append("\n\n" + catalog)
        if active_skills:
            active_prompt, _ = registry.format_active_skills(
                active_skills,
                query=effective_query,
                matched_triggers=matched_triggers,
            )
            if active_prompt:
                system_parts.append("\n\n" + active_prompt)
        system_prompt = "".join(system_parts)

        tools = params.tools or []
        tool_instances = {}
        for tool in tools:
            name = self._get_tool_name(tool)
            if name and name != LOAD_SKILL_TOOL:
                tool_instances[name] = tool

        all_prompt_tools = [
            tool for tool in self._init_prompt_tools(tools) if tool.name != LOAD_SKILL_TOOL
        ]
        load_skill_tool = self._load_skill_tool_definition()

        history_prompt_messages = params.model.history_prompt_messages or []
        messages: List[PromptMessage] = list(history_prompt_messages)
        messages.insert(0, SystemPromptMessage(content=system_prompt))
        messages.append(UserPromptMessage(content=effective_query))

        iteration = 0
        completed = False
        total_retry_wait = 0.0
        model_config = LLMModelConfig(**params.model.model_dump(mode="json"))
        model_name = params.model.model
        model_provider = params.model.provider

        while iteration < params.maximum_iterations:
            iteration += 1
            iteration_started = time.perf_counter()
            iteration_log = self.create_log_message(
                label=f"Iteration {iteration}",
                data={"iteration": iteration},
                metadata={"started_at": iteration_started},
                status=ToolInvokeMessage.LogMessage.LogStatus.START,
            )
            yield iteration_log

            model_log = self.create_log_message(
                label=f"{model_name} Thinking",
                data={},
                metadata={
                    "provider": model_provider,
                    "started_at": time.perf_counter(),
                },
                status=ToolInvokeMessage.LogMessage.LogStatus.START,
                parent=iteration_log,
            )
            yield model_log

            try:
                visible_emitted = False
                retry_attempt = 0

                while True:
                    response_text = ""
                    raw_tool_calls: List[Any] = []
                    think_filter = ThinkTagFilter(show_reasoning=params.show_reasoning)

                    try:
                        allowed_tools = registry.get_allowed_tools(active_skills)
                        current_tools = [
                            tool
                            for tool in all_prompt_tools
                            if allowed_tools is None or tool.name in allowed_tools
                        ]
                        has_unloaded_skills = any(name not in active_skills for name in all_skill_names)
                        if (
                            params.skill_selection_mode == "auto"
                            and has_unloaded_skills
                        ):
                            current_tools.append(load_skill_tool)

                        llm_response = self.session.model.llm.invoke(
                            model_config=model_config,
                            prompt_messages=messages,
                            tools=current_tools or None,
                            stream=True,
                        )

                        for chunk in llm_response:
                            delta = getattr(chunk, "delta", None)
                            message = getattr(delta, "message", None) if delta is not None else None
                            if message is None:
                                continue

                            delta_text = extract_text_content(getattr(message, "content", None))
                            if delta_text:
                                response_text += delta_text
                                visible = think_filter.feed(delta_text)
                                if visible:
                                    visible_emitted = True
                                    yield self.create_text_message(visible)

                            if getattr(message, "tool_calls", None):
                                raw_tool_calls = list(message.tool_calls)

                        tail = think_filter.flush()
                        if tail:
                            visible_emitted = True
                            yield self.create_text_message(tail)

                        tool_calls = self._normalize_tool_calls(raw_tool_calls)
                        break
                    except Exception as exc:
                        can_retry = (
                            params.retry_on_failure
                            and retry_attempt < params.max_retries
                            and not visible_emitted
                            and is_retryable_error(exc)
                        )
                        if not can_retry:
                            raise

                        delay = compute_retry_delay(
                            params.retry_interval_ms,
                            retry_attempt,
                            exc,
                        )
                        if total_retry_wait + delay > MAX_TOTAL_RETRY_WAIT_SECONDS:
                            raise

                        retry_attempt += 1
                        total_retry_wait += delay
                        retry_log = self.create_log_message(
                            label=f"Retry {retry_attempt}/{params.max_retries}",
                            data={
                                "error": str(exc),
                                "delay_seconds": round(delay, 3),
                            },
                            metadata={"started_at": time.perf_counter()},
                            status=ToolInvokeMessage.LogMessage.LogStatus.START,
                            parent=model_log,
                        )
                        yield retry_log
                        time.sleep(delay)
                        yield self.finish_log_message(
                            log=retry_log,
                            data={
                                "status": "retrying",
                                "attempt": retry_attempt,
                                "delay_seconds": round(delay, 3),
                            },
                            metadata={"finished_at": time.perf_counter()},
                        )

                yield self.finish_log_message(
                    log=model_log,
                    data={
                        "response_length": len(response_text),
                        "has_tool_calls": len(tool_calls) > 0,
                        "tool_calls": str(tool_calls)[:500] if tool_calls else "",
                    },
                    metadata={
                        "finished_at": time.perf_counter(),
                        "elapsed_time": time.perf_counter() - iteration_started,
                    },
                )

                if not tool_calls:
                    completed = True
                    yield self.finish_log_message(
                        log=iteration_log,
                        data={"status": "completed", "response": response_text[:200]},
                        metadata={
                            "finished_at": time.perf_counter(),
                            "elapsed_time": time.perf_counter() - iteration_started,
                        },
                    )
                    break

                messages.append(
                    AssistantPromptMessage(
                        content=response_text,
                        tool_calls=tool_calls,
                    )
                )

                for tool_call in tool_calls:
                    tool_call_id = tool_call.id
                    tool_name = tool_call.function.name
                    raw_arguments = tool_call.function.arguments
                    tool_log = self.create_log_message(
                        label=f"Tool: {tool_name}",
                        data={"arguments": raw_arguments},
                        metadata={"started_at": time.perf_counter()},
                        status=ToolInvokeMessage.LogMessage.LogStatus.START,
                        parent=iteration_log,
                    )
                    yield tool_log

                    try:
                        tool_args = self._parse_tool_arguments(raw_arguments)
                        if tool_name == LOAD_SKILL_TOOL:
                            requested = tool_args.get("name")
                            if not isinstance(requested, str) or not requested.strip():
                                raise ValueError("load_skill requires a non-empty string 'name'")
                            requested = requested.strip()
                            if requested in active_skills:
                                tool_result = (
                                    f"Skill '{requested}' is already loaded. "
                                    "Use the instructions from its previous load_skill result."
                                )
                            else:
                                instructions = activate_skill(requested)
                                tool_result = f"## Skill: {requested}\n\n{instructions}"
                        else:
                            if tool_name not in tool_instances:
                                raise ValueError(f"Unknown tool: {tool_name}")

                            allowed_tools = registry.get_allowed_tools(active_skills)
                            if allowed_tools is not None and tool_name not in allowed_tools:
                                allowed_text = ", ".join(sorted(allowed_tools)) or "none"
                                raise PermissionError(
                                    f"Tool '{tool_name}' is not allowed by the active skills. "
                                    f"Allowed external tools: {allowed_text}"
                                )

                            tool_instance = tool_instances[tool_name]
                            runtime_params = (
                                tool_instance.get("runtime_parameters", {})
                                if isinstance(tool_instance, dict)
                                else getattr(tool_instance, "runtime_parameters", None) or {}
                            )
                            provider_type = getattr(
                                tool_instance, "provider_type", ToolProviderType.BUILT_IN
                            )
                            if not isinstance(provider_type, ToolProviderType):
                                provider_type = ToolProviderType(provider_type)

                            tool_result_parts = []
                            for result in self.session.tool.invoke(
                                provider_type=provider_type,
                                provider=self._get_tool_provider(tool_instance),
                                tool_name=self._get_tool_name(tool_instance),
                                parameters={**runtime_params, **tool_args},
                            ):
                                result_message = getattr(result, "message", None)
                                if result_message is not None:
                                    text = extract_tool_result_text(result_message)
                                    if text:
                                        tool_result_parts.append(text)

                            tool_result = "\n".join(tool_result_parts) or "Tool executed successfully"

                        yield self.finish_log_message(
                            log=tool_log,
                            data={"result": tool_result[:500]},
                            metadata={"finished_at": time.perf_counter()},
                        )
                        messages.append(
                            ToolPromptMessage(
                                content=tool_result,
                                tool_call_id=tool_call_id,
                            )
                        )
                    except Exception as exc:
                        error_msg = f"Tool error: {exc}"
                        yield self.finish_log_message(
                            log=tool_log,
                            data={"error": error_msg},
                            metadata={"finished_at": time.perf_counter()},
                            status=ToolInvokeMessage.LogMessage.LogStatus.ERROR,
                        )
                        messages.append(
                            ToolPromptMessage(
                                content=error_msg,
                                tool_call_id=tool_call_id,
                            )
                        )

                yield self.finish_log_message(
                    log=iteration_log,
                    data={
                        "status": "tool_calls_completed",
                        "tools_called": [call.function.name for call in tool_calls],
                    },
                    metadata={
                        "finished_at": time.perf_counter(),
                        "elapsed_time": time.perf_counter() - iteration_started,
                    },
                )
            except Exception as exc:
                error_details = f"{type(exc).__name__}: {exc}"
                if params.debug_mode:
                    error_details += f"\n\nTraceback:\n{traceback.format_exc()}"
                yield self.finish_log_message(
                    log=model_log,
                    data={"error": error_details},
                    metadata={"finished_at": time.perf_counter()},
                    status=ToolInvokeMessage.LogMessage.LogStatus.ERROR,
                )
                yield self.finish_log_message(
                    log=iteration_log,
                    data={"status": "error", "error": error_details},
                    metadata={
                        "finished_at": time.perf_counter(),
                        "elapsed_time": time.perf_counter() - iteration_started,
                    },
                    status=ToolInvokeMessage.LogMessage.LogStatus.ERROR,
                )
                if params.debug_mode:
                    yield self.create_text_message(f"\n\nError: {error_details}")
                raise

        if not completed and iteration >= params.maximum_iterations:
            yield self.create_text_message(
                f"\n\n⚠️ Reached maximum iterations ({params.maximum_iterations})"
            )
