import json
from types import SimpleNamespace
from unittest import mock

import pytest

from dify_plugin.entities.agent import AgentRuntime
from dify_plugin.entities.model.message import (
    AssistantPromptMessage,
    DocumentPromptMessageContent,
    ImagePromptMessageContent,
    TextPromptMessageContent,
    ToolPromptMessage,
    UserPromptMessage,
)
from dify_plugin.entities.tool import ToolProviderType
from dify_plugin.interfaces.agent import ToolEntity

from strategies.skill_agent import SkillAgentAgentStrategy


CUSTOM_SKILLS = """---
name: sql-helper
description: Helps write SQL queries
triggers: sql, database
priority: 5
---
SQL INSTRUCTIONS UNIQUE
---
name: docs-helper
description: Writes user documentation
triggers: readme, docs
priority: 4
---
DOCS INSTRUCTIONS UNIQUE
---
name: restricted-helper
description: Uses only the allowed external tool
allowed_tools: allowed_tool
---
RESTRICTED INSTRUCTIONS UNIQUE
"""


def chunk(content=None, tool_calls=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(delta=SimpleNamespace(message=message))


def tool_call(call_id, name, arguments):
    return AssistantPromptMessage.ToolCall(
        id=call_id,
        type="function",
        function=AssistantPromptMessage.ToolCall.ToolCallFunction(
            name=name,
            arguments=arguments,
        ),
    )


def make_tool(name, provider="fake-provider", provider_type=ToolProviderType.BUILT_IN):
    return ToolEntity.model_validate(
        {
            "identity": {
                "author": "tests",
                "name": name,
                "provider": provider,
                "label": {"en_US": name},
            },
            "description": {"human": {"en_US": name}, "llm": f"{name} tool"},
            "parameters": [],
            "provider_type": provider_type,
        }
    )


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def invoke(self, model_config, prompt_messages, tools, stream=True):
        self.calls.append(
            {
                "model_config": model_config,
                "messages": list(prompt_messages),
                "tools": list(tools or []),
                "stream": stream,
            }
        )
        response = self.responses.pop(0)

        def generator():
            for item in response:
                if isinstance(item, BaseException):
                    raise item
                yield item

        return generator()


class FakeTools:
    def __init__(self, handlers=None):
        self.handlers = handlers or {}
        self.calls = []

    def invoke(self, provider_type, provider, tool_name, parameters):
        self.calls.append(
            {
                "provider_type": provider_type,
                "provider": provider,
                "tool_name": tool_name,
                "parameters": parameters,
            }
        )
        handler = self.handlers[tool_name]

        def generator():
            result = handler(parameters)
            if isinstance(result, BaseException):
                raise result
            for item in result:
                yield SimpleNamespace(message=item)

        return generator()


def make_strategy(responses, handlers=None, tools=None):
    llm = FakeLLM(responses)
    tool_invoker = FakeTools(handlers)
    session = SimpleNamespace(
        model=SimpleNamespace(llm=llm),
        tool=tool_invoker,
    )
    strategy = SkillAgentAgentStrategy(
        runtime=AgentRuntime(user_id="test-user"),
        session=session,
    )
    return strategy, llm, tool_invoker, tools


def make_params(**overrides):
    params = {
        "model": {
            "provider": "test-provider",
            "model": "fake-model",
            "model_type": "llm",
            "mode": "chat",
            "completion_params": {},
            "history_prompt_messages": [],
        },
        "tools": None,
        "query": "hello",
    }
    params.update(overrides)
    return params


def is_message_type(message, type_name):
    return message.type.value == type_name


def visible_texts(messages):
    return [
        message.message.text
        for message in messages
        if is_message_type(message, "text")
    ]


def logs(messages):
    return [message.message for message in messages if is_message_type(message, "log")]


def tool_names(call):
    return [tool.name for tool in call["tools"]]


def test_block_content_is_streamed_as_text():
    strategy, llm, _, _ = make_strategy(
        [
            [
                chunk(
                    [
                        "Hello ",
                        {"type": "text", "data": "world"},
                        SimpleNamespace(type="text", data="!"),
                        {"type": "image", "data": "ignored"},
                    ]
                )
            ]
        ]
    )
    messages = list(strategy.invoke(make_params()))
    assert visible_texts(messages) == ["Hello world!"]
    assert len(llm.calls) == 1


def test_multimodal_history_is_sanitized_before_model_call():
    document = DocumentPromptMessageContent(
        format="pdf",
        base64_data="JVBERi0=",
        url="https://example.invalid/doc.pdf",
        mime_type="application/pdf",
        filename="doc.pdf",
    )
    image = ImagePromptMessageContent(
        format="png",
        base64_data="iVBORw0KGgo=",
        url="https://example.invalid/image.png",
        mime_type="image/png",
        filename="image.png",
    )
    history = [
        UserPromptMessage(
            content=[TextPromptMessageContent(data="First question about file"), document]
        ),
        AssistantPromptMessage(content="First answer"),
        UserPromptMessage(
            content=[image, TextPromptMessageContent(data="And image context")]
        ),
        UserPromptMessage(content=[document]),
    ]
    params = make_params(query="Second question")
    params["model"]["history_prompt_messages"] = [
        message.model_dump(mode="json") for message in history
    ]
    strategy, llm, _, _ = make_strategy([[chunk("Second answer")]])

    messages = list(strategy.invoke(params))

    assert visible_texts(messages) == ["Second answer"]
    sent_messages = llm.calls[0]["messages"]
    assert [message.content for message in sent_messages[1:]] == [
        "First question about file",
        "First answer",
        "And image context",
        "Second question",
    ]
    assert all(isinstance(message.content, str) for message in sent_messages)
    serialized = json.dumps(
        [message.model_dump(mode="json") for message in sent_messages],
        ensure_ascii=False,
    )
    assert '"document"' not in serialized
    assert '"image"' not in serialized
    assert "base64" not in serialized


def test_multiple_tools_in_one_round_and_tool_result_text():
    def echo(arguments):
        return [SimpleNamespace(text=f"result:{arguments['value']}")]

    tools = [make_tool("echo")]
    calls = [
        chunk(
            tool_calls=[
                tool_call("call_a", "echo", '{"value":"a"}'),
                tool_call("call_b", "echo", '{"value":"b"}'),
            ]
        )
    ]
    strategy, llm, tool_invoker, _ = make_strategy(
        [calls, [chunk("done")]],
        handlers={"echo": echo},
        tools=tools,
    )
    messages = list(strategy.invoke(make_params(tools=tools)))

    assert visible_texts(messages) == ["done"]
    assert len(llm.calls) == 2
    assert tool_names(llm.calls[0]) == ["echo"]
    assert [call["parameters"] for call in tool_invoker.calls] == [
        {"value": "a"},
        {"value": "b"},
    ]
    assert all(
        call["provider_type"] == ToolProviderType.BUILT_IN
        for call in tool_invoker.calls
    )

    tool_messages = [
        message for message in llm.calls[1]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert [(message.tool_call_id, message.content) for message in tool_messages] == [
        ("call_a", "result:a"),
        ("call_b", "result:b"),
    ]


def test_tool_errors_are_returned_to_model_without_aborting_other_calls():
    def handler(arguments):
        if arguments["value"] == "boom":
            return RuntimeError("boom")
        return [SimpleNamespace(text="ok result")]

    tools = [make_tool("echo")]
    calls = [
        chunk(
            tool_calls=[
                tool_call("ok", "echo", '{"value":"ok"}'),
                tool_call("fail", "echo", '{"value":"boom"}'),
                tool_call("bad_json", "echo", "{not-json"),
            ]
        )
    ]
    strategy, llm, tool_invoker, _ = make_strategy(
        [calls, [chunk("recovered")]],
        handlers={"echo": handler},
        tools=tools,
    )
    messages = list(strategy.invoke(make_params(tools=tools)))

    assert visible_texts(messages) == ["recovered"]
    assert [call["parameters"]["value"] for call in tool_invoker.calls] == ["ok", "boom"]

    tool_messages = [
        message for message in llm.calls[1]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert tool_messages[0].content == "ok result"
    assert tool_messages[1].content == "Tool error: boom"
    assert "Invalid tool call arguments JSON" in tool_messages[2].content

    tool_logs = [log for log in logs(messages) if log.label.startswith("Tool:")]
    assert [log.status.value for log in tool_logs].count("error") == 2


def test_multiple_iterations_and_success_on_last_allowed_iteration():
    def echo(arguments):
        return [SimpleNamespace(text="result")]

    tools = [make_tool("echo")]
    responses = [
        [chunk(tool_calls=[tool_call("c1", "echo", '{"value":1}')])],
        [chunk(tool_calls=[tool_call("c2", "echo", '{"value":2}')])],
        [chunk("finished on last iteration")],
    ]
    strategy, llm, tool_invoker, _ = make_strategy(
        responses,
        handlers={"echo": echo},
        tools=tools,
    )
    messages = list(strategy.invoke(make_params(tools=tools, maximum_iterations=3)))
    assert visible_texts(messages) == ["finished on last iteration"]
    assert len(llm.calls) == 3
    assert len(tool_invoker.calls) == 2
    assert not any("Reached maximum iterations" in text for text in visible_texts(messages))


def test_iteration_exhaustion_warns_and_does_not_call_model_again():
    def echo(arguments):
        return [SimpleNamespace(text="result")]

    tools = [make_tool("echo")]
    responses = [
        [chunk(tool_calls=[tool_call("c1", "echo", '{"value":1}')])],
        [chunk(tool_calls=[tool_call("c2", "echo", '{"value":2}')])],
    ]
    strategy, llm, tool_invoker, _ = make_strategy(
        responses,
        handlers={"echo": echo},
        tools=tools,
    )
    messages = list(strategy.invoke(make_params(tools=tools, maximum_iterations=2)))
    assert len(llm.calls) == 2
    assert len(tool_invoker.calls) == 2
    assert "Reached maximum iterations (2)" in "".join(visible_texts(messages))


def test_retry_on_429_then_success():
    strategy, llm, _, _ = make_strategy(
        [
            [Exception("Rate Limit Error: 429 Too Many Requests")],
            [chunk("recovered")],
        ]
    )
    params = make_params(max_retries=2, retry_interval_ms=100)
    with mock.patch("strategies.skill_agent.time.sleep") as sleep:
        messages = list(strategy.invoke(params))

    assert visible_texts(messages) == ["recovered"]
    assert len(llm.calls) == 2
    assert sleep.call_count == 1
    assert 0.08 <= sleep.call_args.args[0] <= 0.12
    assert any(log.label == "Retry 1/2" for log in logs(messages))


def test_retry_exhaustion_raises_and_marks_logs_error():
    responses = [
        [Exception("Rate Limit Error: 429 Too Many Requests")],
        [Exception("Rate Limit Error: 429 Too Many Requests")],
        [Exception("Rate Limit Error: 429 Too Many Requests")],
    ]
    strategy, llm, _, _ = make_strategy(responses)
    params = make_params(max_retries=2, retry_interval_ms=100)
    emitted = []
    with mock.patch("strategies.skill_agent.time.sleep") as sleep:
        with pytest.raises(Exception, match="Rate Limit Error"):
            for message in strategy.invoke(params):
                emitted.append(message)

    assert len(llm.calls) == 3
    assert sleep.call_count == 2
    error_logs = [log for log in logs(emitted) if log.status.value == "error"]
    assert {"Iteration 1", "fake-model Thinking"} <= {log.label for log in error_logs}


def test_non_retryable_error_is_not_retried():
    strategy, llm, _, _ = make_strategy(
        [[Exception("401 Unauthorized: incorrect api key")], [chunk("must not happen")]]
    )
    params = make_params(max_retries=3, retry_interval_ms=100)
    with mock.patch("strategies.skill_agent.time.sleep") as sleep:
        with pytest.raises(Exception, match="401 Unauthorized"):
            list(strategy.invoke(params))
    assert len(llm.calls) == 1
    assert sleep.call_count == 0


def test_retry_disabled_by_max_retries_zero():
    strategy, llm, _, _ = make_strategy(
        [[Exception("HTTP 429 Too Many Requests")], [chunk("must not happen")]]
    )
    with mock.patch("strategies.skill_agent.time.sleep") as sleep:
        with pytest.raises(Exception, match="429"):
            list(strategy.invoke(make_params(max_retries=0)))
    assert len(llm.calls) == 1
    assert sleep.call_count == 0


def test_no_retry_after_visible_output_started():
    strategy, llm, _, _ = make_strategy(
        [[chunk("partial"), Exception("Rate Limit Error: 429 Too Many Requests")]]
    )
    seen = []
    with mock.patch("strategies.skill_agent.time.sleep") as sleep:
        with pytest.raises(Exception, match="Rate Limit Error"):
            for message in strategy.invoke(make_params()):
                if is_message_type(message, "text"):
                    seen.append(message.message.text)
    assert seen == ["partial"]
    assert len(llm.calls) == 1
    assert sleep.call_count == 0


def test_hidden_reasoning_does_not_prevent_retry():
    strategy, llm, _, _ = make_strategy(
        [
            [chunk("<think>unfinished thought"), Exception("429 Too Many Requests")],
            [chunk("recovered")],
        ]
    )
    with mock.patch("strategies.skill_agent.time.sleep"):
        messages = list(strategy.invoke(make_params(show_reasoning=False)))
    assert visible_texts(messages) == ["recovered"]
    assert len(llm.calls) == 2


def test_keyword_mode_keeps_trigger_selection():
    strategy, llm, _, _ = make_strategy([[chunk("done")]])
    messages = list(strategy.invoke(make_params(custom_skills=CUSTOM_SKILLS, query="sql")))
    assert visible_texts(messages) == ["done"]
    system_prompt = llm.calls[0]["messages"][0].content
    assert "SQL INSTRUCTIONS UNIQUE" in system_prompt
    assert "DOCS INSTRUCTIONS UNIQUE" not in system_prompt
    assert tool_names(llm.calls[0]) == []


def test_keyword_mode_no_match_does_not_activate_skill():
    strategy, llm, _, _ = make_strategy([[chunk("done")]])
    list(strategy.invoke(make_params(custom_skills=CUSTOM_SKILLS, query="unrelated words")))
    system_prompt = llm.calls[0]["messages"][0].content
    assert "SQL INSTRUCTIONS UNIQUE" not in system_prompt
    assert "DOCS INSTRUCTIONS UNIQUE" not in system_prompt
    assert "RESTRICTED INSTRUCTIONS UNIQUE" not in system_prompt


def test_explicit_slash_command_loads_skill_and_strips_command():
    strategy, llm, _, _ = make_strategy([[chunk("done")]])
    list(strategy.invoke(make_params(custom_skills=CUSTOM_SKILLS, query="/docs-helper write guide")))
    first_call = llm.calls[0]
    assert "DOCS INSTRUCTIONS UNIQUE" in first_call["messages"][0].content
    assert first_call["messages"][-1].content == "write guide"
    assert tool_names(first_call) == []


def test_pinned_skill_loads_even_without_trigger():
    strategy, llm, _, _ = make_strategy([[chunk("done")]])
    list(
        strategy.invoke(
            make_params(
                custom_skills=CUSTOM_SKILLS,
                pinned_skills="docs-helper",
                query="unrelated",
            )
        )
    )
    assert "DOCS INSTRUCTIONS UNIQUE" in llm.calls[0]["messages"][0].content


def test_auto_mode_catalog_then_sequential_load_skill():
    responses = [
        [chunk(tool_calls=[tool_call("s1", "load_skill", '{"name":"sql-helper"}')])],
        [chunk(tool_calls=[tool_call("s2", "load_skill", '{"name":"docs-helper"}')])],
        [chunk("used both")],
    ]
    strategy, llm, _, _ = make_strategy(responses)
    messages = list(
        strategy.invoke(
            make_params(
                custom_skills=CUSTOM_SKILLS,
                query="help with my task",
                auto_skill_selection=True,
            )
        )
    )

    assert visible_texts(messages) == ["used both"]
    assert len(llm.calls) == 3
    first_prompt = llm.calls[0]["messages"][0].content
    assert "# Available Skills" in first_prompt
    assert "`sql-helper`" in first_prompt
    assert "`docs-helper`" in first_prompt
    assert "SQL INSTRUCTIONS UNIQUE" not in first_prompt
    assert "DOCS INSTRUCTIONS UNIQUE" not in first_prompt
    assert tool_names(llm.calls[0]) == ["load_skill"]

    second_tool_messages = [
        message for message in llm.calls[1]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert "SQL INSTRUCTIONS UNIQUE" in second_tool_messages[-1].content
    third_tool_messages = [
        message for message in llm.calls[2]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert "SQL INSTRUCTIONS UNIQUE" in third_tool_messages[0].content
    assert "DOCS INSTRUCTIONS UNIQUE" in third_tool_messages[1].content
    assert any(log.label == "Tool: load_skill" for log in logs(messages))


def test_auto_mode_loads_skill_without_triggers():
    responses = [
        [chunk(tool_calls=[tool_call("s1", "load_skill", '{"name":"restricted-helper"}')])],
        [chunk("done")],
    ]
    strategy, llm, _, _ = make_strategy(responses)
    list(
        strategy.invoke(
            make_params(
                custom_skills=CUSTOM_SKILLS,
                query="do the restricted task",
                auto_skill_selection=True,
            )
        )
    )
    tool_messages = [
        message for message in llm.calls[1]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert "RESTRICTED INSTRUCTIONS UNIQUE" in tool_messages[-1].content


def test_auto_mode_unknown_skill_is_returned_as_tool_error():
    responses = [
        [chunk(tool_calls=[tool_call("s1", "load_skill", '{"name":"missing"}')])],
        [chunk("handled")],
    ]
    strategy, llm, _, _ = make_strategy(responses)
    messages = list(
        strategy.invoke(
            make_params(
                custom_skills=CUSTOM_SKILLS,
                query="task",
                auto_skill_selection=True,
            )
        )
    )
    assert visible_texts(messages) == ["handled"]
    tool_messages = [
        message for message in llm.calls[1]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert "Unknown skill 'missing'" in tool_messages[-1].content


def test_twelve_large_skills_can_be_loaded_without_count_or_size_limits():
    skill_texts = []
    blocks = []
    for index in range(12):
        text = (
            f"SKILL-{index}-BEGIN\n"
            + ("x" * 22000)
            + f"\nSKILL-{index}-END"
        )
        skill_texts.append(text)
        blocks.append(
            f"---\nname: skill-{index}\ndescription: Large skill {index}\n"
            f"triggers: rare-trigger-{index}\n---\n{text}\n"
        )
    custom_skills = "\n".join(blocks)
    assert len(custom_skills) > 250000

    responses = [
        [chunk(tool_calls=[tool_call(f"load-{index}", "load_skill", f'{{"name":"skill-{index}"}}')])]
        for index in range(12)
    ]
    responses.append([chunk("all skills used")])
    strategy, llm, _, _ = make_strategy(responses)

    messages = list(
        strategy.invoke(
            make_params(
                custom_skills=custom_skills,
                query="use all available skills",
                auto_skill_selection=True,
                maximum_iterations=100,
            )
        )
    )

    assert visible_texts(messages) == ["all skills used"]
    assert len(llm.calls) == 13
    assert all("load_skill" in tool_names(call) for call in llm.calls[:12])
    assert "load_skill" not in tool_names(llm.calls[12])

    tool_messages = [
        message for message in llm.calls[12]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert len(tool_messages) == 12
    for index, (message, expected) in enumerate(zip(tool_messages, skill_texts)):
        assert message.content.startswith(f"## Skill: skill-{index}")
        assert expected in message.content
        assert message.content.endswith(expected)


def test_allowed_tools_enforced_after_auto_skill_load():
    def handler(arguments):
        return [SimpleNamespace(text="external result")]

    tools = [make_tool("allowed_tool"), make_tool("blocked_tool")]
    responses = [
        [chunk(tool_calls=[tool_call("s1", "load_skill", '{"name":"restricted-helper"}')])],
        [
            chunk(
                tool_calls=[
                    tool_call("t1", "allowed_tool", "{}"),
                    tool_call("t2", "blocked_tool", "{}"),
                ]
            )
        ],
        [chunk("done")],
    ]
    strategy, llm, tool_invoker, _ = make_strategy(
        responses,
        handlers={"allowed_tool": handler, "blocked_tool": handler},
        tools=tools,
    )
    messages = list(
        strategy.invoke(
            make_params(
                custom_skills=CUSTOM_SKILLS,
                query="do the restricted task",
                auto_skill_selection=True,
                tools=tools,
            )
        )
    )

    assert visible_texts(messages) == ["done"]
    assert "allowed_tool" in tool_names(llm.calls[0])
    assert "blocked_tool" in tool_names(llm.calls[0])
    assert "allowed_tool" in tool_names(llm.calls[1])
    assert "blocked_tool" not in tool_names(llm.calls[1])
    assert [call["tool_name"] for call in tool_invoker.calls] == ["allowed_tool"]

    tool_messages = [
        message for message in llm.calls[2]["messages"] if isinstance(message, ToolPromptMessage)
    ]
    assert tool_messages[-2].content == "external result"
    assert "not allowed by the active skills" in tool_messages[-1].content


def test_show_reasoning_true_preserves_think_tags():
    strategy, _, _, _ = make_strategy(
        [[chunk("<think>plan</think>"), chunk("answer")]]
    )
    messages = list(strategy.invoke(make_params(show_reasoning=True)))
    assert "".join(visible_texts(messages)) == "<think>plan</think>answer"


def test_show_reasoning_false_hides_tags_but_keeps_raw_history():
    tools = [make_tool("echo")]
    responses = [
        [
            chunk("<think>hidden "),
            chunk("plan</think>"),
            chunk(tool_calls=[tool_call("c1", "echo", "{}")]),
        ],
        [chunk("final answer")],
    ]
    strategy, llm, _, _ = make_strategy(
        responses,
        handlers={"echo": lambda arguments: [SimpleNamespace(text="result")]},
        tools=tools,
    )
    messages = list(
        strategy.invoke(
            make_params(tools=tools, show_reasoning=False)
        )
    )
    assert visible_texts(messages) == ["final answer"]
    assistant_messages = [
        message
        for message in llm.calls[1]["messages"]
        if isinstance(message, AssistantPromptMessage)
    ]
    assert assistant_messages[-1].content == "<think>hidden plan</think>"
    assert assistant_messages[-1].tool_calls[0].id == "c1"


def test_debug_mode_still_outputs_diagnostics():
    strategy, _, _, _ = make_strategy([[chunk("done")]])
    messages = list(
        strategy.invoke(
            make_params(custom_skills=CUSTOM_SKILLS, query="sql", debug_mode=True)
        )
    )
    combined = "".join(visible_texts(messages))
    assert "Custom skills parameter received" in combined
    assert "Loaded 3 custom skill(s)" in combined
    assert "Activated skills by keywords: sql-helper" in combined
