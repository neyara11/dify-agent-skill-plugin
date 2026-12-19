# Agent Skill Plugin

[Русский](./readme/README_ru_RU.md) | [中文](./readme/README_zh_Hans.md)

## Overview

Agent Skill Plugin is an intelligent agent strategy plugin for the Dify platform that dynamically activates specialized skills based on user queries. Inspired by Claude Code Skills and OpenAI Agents Codex Tool concepts.

## ✨ Core Features

| Feature | Description |
|---------|-------------|
| 🎯 **Multi-Skill Architecture** | Load and manage multiple specialized skills |
| 🔍 **Flexible Skill Selection** | Keyword triggers or model-driven selection from a skill catalog |
| 🛠️ **Tool Integration** | Seamlessly integrates with Dify's built-in tools |
| 📝 **Easy Creation** | Define custom skills in the Dify interface using SKILL.md frontmatter format |
| 🔄 **Streaming Responses** | Real-time streaming output with debug logging |
| ♻️ **LLM Retries** | Retry transient rate-limit, timeout and gateway errors with backoff |

## ⚙️ Configuration Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `model` | model-selector | ✅ | - | LLM model to use |
| `tools` | array[tools] | ❌ | - | External tools available |
| `query` | string | ✅ | - | User query to process |
| `custom_skills` | string | ❌ | - | Custom skills in SKILL.md frontmatter format (`---` delimited) |
| `auto_skill_selection` | boolean | ❌ | false | Off: keyword triggers. On: the model loads relevant skills from the catalog with `load_skill` |
| `pinned_skills` | string | ❌ | - | Comma-separated skill names loaded on every run |
| `debug_mode` | boolean | ❌ | false | Enable debug logging |
| `show_reasoning` | boolean | ❌ | true | Pass through model reasoning tags; disable to hide reasoning from the response |
| `retry_on_failure` | boolean | ❌ | true | Retry transient LLM invocation failures |
| `max_retries` | number | ❌ | 3 | Maximum LLM retries per iteration (0–10) |
| `retry_interval_ms` | number | ❌ | 1000 | Initial retry delay before exponential backoff (100–30000 ms) |
| `maximum_iterations` | number | ✅ | 100 | Max tool call iterations (1–100) |

## 📦 Custom Skills

Define custom skills using SKILL.md frontmatter format in Dify interface:

```text
---
name: translation-helper
description: Helps translate text between languages
triggers: translate, translation
priority: 5
category: language
---
# Translation Helper

When translating:
1. Identify source and target languages
2. Provide accurate translations
3. Explain nuances or alternatives

---
name: sql-helper
description: Helps write and optimize SQL queries
triggers: sql, database, query
priority: 5
---
# SQL Helper

Assist users with SQL-related tasks:
- Write efficient queries
- Optimize existing queries
- Explain query execution plans
```

## 🧭 Skill Selection

- **`auto_skill_selection=false`** keeps the original behavior: skills are selected when their `triggers` match the user query. This is the default for compatibility.
- **`auto_skill_selection=true`** adds an `Available Skills` catalog to the system prompt. The model calls the internal `load_skill(name)` tool to read a skill's full instructions when needed. `triggers` are optional in this mode.
- A leading `/skill-name` explicitly loads that skill in either mode; the command prefix is removed from the model query.
- `pinned_skills` loads the listed skills at the start of every run.
- If an active skill defines `allowed_tools`, only those external tools are offered to the model and callable by it. When several restricted skills are active, their allowed tool lists are combined.

## 🛡️ Reliability

Transient LLM errors such as HTTP 429, 502, 503, 504, timeouts and connection errors are retried inside the strategy with exponential backoff and jitter. `Retry-After` is honored when available. Only the failed LLM call is retried, before any visible output has been emitted. Authorization errors, bad requests, context-length errors and quota exhaustion are not retried.

When retries are exhausted, the error is raised so Dify can apply the node's error-handling strategy. Tool errors are returned to the model as observations so it can recover or choose another tool.

Chat history is sent to the model as text only: document, image, audio and video blocks in historical messages are removed before the model call, while textual parts and message order are preserved.

## 🚀 Getting Started

1. Install the plugin in your Dify workspace
2. Create a new Agent application
3. Select **"Skill Agent (neyara11)"** as the agent strategy
4. Configure model and tools
5. Start chatting - skills activate automatically!

## 📚 Documentation

- [Development Guide](./DEVELOPMENT.md) - Installation, debugging, project structure
- [Privacy Policy](./PRIVACY.md) - Data handling explanation

---

# License

MIT License

# Contributing

Contributions are welcome! Please see [Development Guide](DEVELOPMENT.md) for details.
