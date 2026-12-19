# Agent Skill Plugin

[English](../README.md) | [Русский](./README_ru_RU.md) | 中文

## 概述

Agent Skill Plugin 是一个智能代理策略插件，能够根据用户查询自动匹配和激活专业技能。灵感来源于 Claude Code Skills 和 OpenAI Agents Codex Tool 概念。

## ✨ 核心功能

| 功能 | 描述 |
|-----|------|
| 🎯 **多技能架构** | 同时加载和管理多个专业技能 |
| 🔍 **灵活的技能选择** | 支持关键词触发，也支持模型从技能目录中按需选择 |
| 🛠️ **工具集成** | 与 Dify 内置工具生态系统无缝集成 |
| 📝 **简易创建** | 在 Dify 界面中使用 SKILL.md frontmatter 格式定义自定义技能 |
| 🔄 **流式响应** | 实时流式输出，支持调试日志 |

## ⚙️ 配置参数

| 参数 | 类型 | 必填 | 默认值 | 描述 |
|-----|------|-----|-------|------|
| `model` | model-selector | ✅ | - | 使用的 LLM 模型 |
| `tools` | array[tools] | ❌ | - | 可用的外部工具 |
| `query` | string | ✅ | - | 用户查询 |
| `custom_skills` | string | ❌ | - | SKILL.md frontmatter 格式的自定义技能（`---` 分隔） |
| `auto_skill_selection` | boolean | ❌ | false | 关闭：关键词触发。开启：模型通过 `load_skill` 从目录中按需加载技能 |
| `pinned_skills` | string | ❌ | - | 每次运行都加载的技能名称，用逗号分隔 |
| `debug_mode` | boolean | ❌ | false | 启用调试日志 |
| `show_reasoning` | boolean | ❌ | true | 显示模型推理块；关闭后从回答中隐藏 |
| `retry_on_failure` | boolean | ❌ | true | 临时 LLM 调用失败时重试 |
| `max_retries` | number | ❌ | 3 | 每轮最大重试次数（0–10） |
| `retry_interval_ms` | number | ❌ | 1000 | 初始重试间隔，之后指数退避（100–30000 毫秒） |
| `maximum_iterations` | number | ✅ | 100 | 最大工具调用迭代次数（1–100） |

## 📦 自定义技能

在 Dify 界面中使用 SKILL.md frontmatter 格式定义自定义技能：

```text
---
name: translation-helper
description: 帮助在不同语言之间翻译文本
triggers: translate, 翻译
priority: 5
category: language
---
# 翻译助手

翻译时：
1. 识别源语言和目标语言
2. 提供准确的翻译
3. 解释细微差别或替代方案

---
name: sql-helper
description: 帮助编写和优化 SQL 查询
triggers: sql, database, query
priority: 5
---
# SQL 助手

协助用户完成 SQL 相关任务：
- 编写高效的查询
- 优化现有查询
- 解释查询执行计划
```

## 🧭 技能选择

- **`auto_skill_selection=false`** 保留原有行为：根据用户查询中的 `triggers` 选择技能，默认关闭。
- **`auto_skill_selection=true`** 在系统提示中加入 `Available Skills` 目录。模型需要时调用内部工具 `load_skill(name)` 读取完整指令。此模式下 `triggers` 可以省略。
- 两种模式都支持以 `/skill-name` 开头显式加载技能，命令前缀不会传给模型查询。
- `pinned_skills` 指定的技能会在每次运行时预先加载。
- 技能声明 `allowed_tools` 后，只有列表中的外部工具会提供给模型并可被调用；多个受限技能同时激活时取允许工具列表的并集。

## 🛡️ 稳定性

LLM 遇到 HTTP 429、502、503、504、超时或连接错误时，策略会按指数退避并加入随机抖动自动重试；如提供 `Retry-After` 则优先遵守。只重试失败的 LLM 调用，且仅在尚未向用户输出可见文本时。401/403、400、上下文长度超限和配额耗尽不会重试。

重试耗尽后异常会向上抛出，以便 Dify 执行节点的错误处理策略。工具错误会作为观察结果返回给模型，使其可以修正调用或改用其他工具。

聊天历史在发送给模型前会被清理为纯文本：历史消息中的文档、图片、音频和视频块会被移除，文本内容和消息顺序保持不变。

## 🚀 快速开始

1. 在 Dify 工作区安装插件
2. 创建新的 Agent 应用
3. 选择 **"Skill Agent (neyara11)"** 作为代理策略
4. 配置模型和工具
5. 开始对话 - 技能会自动激活！

## 📚 更多文档

- [开发指南](./DEVELOPMENT.md) - 安装、调试、项目结构
- [隐私政策](./PRIVACY.md) - 数据处理说明
