# Agent Skill Plugin for Dify

A Dify plugin that provides an intelligent agent strategy with support for multiple specialized skills. Inspired by Claude Code Skills and OpenAI Agents Codex Tool concepts.

## Features

- 🎯 **Multi-Skill Support** - Load and use multiple specialized skills
- 🔍 **Smart Skill Matching** - Automatically activates relevant skills based on user queries
- 🛠️ **Tool Integration** - Seamlessly works with Dify's built-in tools
- 📝 **Easy Skill Creation** - Define skills in the Dify interface using SKILL.md frontmatter
- 🔄 **Streaming Responses** - Real-time streaming output with progress logging

## Installation

### From Local Package

1. Package the plugin (run from the **parent directory** of the plugin folder):
   ```bash
   # Navigate to the parent directory first
   cd /path/to/parent
   
   # Package the plugin
   dify plugin package ./dify-agent-skill-plugin
   ```

   > **Note**: The `dify plugin package` command must be run from outside the plugin directory. Running it inside the plugin directory will result in an error.

2. The generated `dify-agent-skill-plugin.difypkg` file will be created in the current directory.

3. Upload the `.difypkg` file to your Dify workspace via the plugin management page.

### Build Notes

- A `.difyignore` file is included to exclude unnecessary files (like `.venv/`, `__pycache__/`, etc.) from the package
- The uncompressed package size must be less than 50MB
- Ensure `manifest.yaml` has proper `storage.size` configured if storage is enabled

### Remote Debug (For Development)

This section explains how to use Dify's remote debugging feature to test the plugin during development. For more details, see the [official documentation](https://docs.dify.ai/zh/develop-plugin/features-and-specs/plugin-types/remote-debug-a-plugin).

#### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

#### 2. Get Debug Key from Dify

1. Open your Dify instance and navigate to **"Plugin Management"** page
2. Click **"Debug Plugin"** button
3. Copy the debug connection information:
   - `REMOTE_INSTALL_URL` - The debug server address (e.g., `debug.dify.ai:5003` or your local server)
   - `REMOTE_INSTALL_KEY` - Your unique debug key (UUID format)

#### 3. Configure Environment Variables

```bash
# Copy the example env file
cp .env.example .env
```

Edit `.env` and fill in your debug information:

```bash
INSTALL_METHOD=remote
REMOTE_INSTALL_URL=debug.dify.ai:5003  # or your server address like 192.168.x.x:5003
REMOTE_INSTALL_KEY=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx  # Your debug key
```

#### 4. Run the Plugin

```bash
python -m main
```

If successful, you should see output like:

```
INFO:dify_plugin.plugin:Installed agent: agent_skill_provider
```

#### 5. Verify Installation

Go back to Dify's Plugin Management page. You should see the plugin listed with a **"debugging"** status. The plugin will now work in your Dify environment while running locally.

#### Troubleshooting

| Error | Solution |
|-------|----------|
| `ValidationError: 'description'` | Ensure `description` is a top-level field in strategy YAML, not inside `identity` |
| Connection refused | Check `REMOTE_INSTALL_URL` matches your Dify server's debug port |
| Invalid key | Regenerate the debug key from Dify's Plugin Management page |

## Usage

1. Create a new Agent application in Dify
2. Select "Skill Agent (neyara11)" as the agent strategy
3. Configure the model and tools
4. Start chatting!

The agent will automatically match your queries to relevant skills and use them to provide enhanced responses.

## Agent Parameters

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `model` | model-selector | Yes | - | LLM model to use |
| `tools` | array[tools] | No | - | External tools available to the agent |
| `query` | string | Yes | - | User query to process |
| `custom_skills` | string | No | - | Custom skills in SKILL.md frontmatter format (`---` delimited) |
| `auto_skill_selection` | boolean | No | false | Off: trigger matching; on: catalog + model-called `load_skill` |
| `pinned_skills` | string | No | - | Comma-separated skill names loaded at the start of every run |
| `debug_mode` | boolean | No | false | Enable debug logging to show skill loading and matching info |
| `show_reasoning` | boolean | No | true | Keep reasoning tags in output; false strips `<think>...</think>` from visible text |
| `retry_on_failure` | boolean | No | true | Retry transient LLM failures inside the strategy |
| `max_retries` | number | No | 3 | Maximum LLM retries per iteration (0–10) |
| `retry_interval_ms` | number | No | 1000 | Initial retry delay in milliseconds (100–30000) |
| `maximum_iterations` | number | No | 100 | Max tool call iterations (1–100) |

### Skill Selection Modes

- `auto_skill_selection=false` is the default and preserves trigger-based activation. A skill with no `triggers` is never selected by keywords.
- `auto_skill_selection=true` exposes an `Available Skills` catalog (name and description) and lets the model call `load_skill(name)` to load full instructions. Skills can be loaded one after another during the agent loop.
- A query starting with `/skill-name` (multiple leading commands are supported) explicitly loads that skill and removes the command from the query sent to the model.
- `pinned_skills` are loaded before the first model call in any mode.
- If any active skill declares `allowed_tools`, the agent may call only the union of tools listed by active restricted skills. An empty list blocks all external tools. Internal `load_skill` calls are not restricted.

### Retries and Errors

- Retryable LLM failures: HTTP 408/429/502/503/504, timeouts, connection errors and provider rate-limit/server-unavailable errors. Authentication, bad-request, context-length and quota errors are never retried.
- Delay starts at `retry_interval_ms`, doubles per retry and includes ±20% jitter. A provider `Retry-After` value overrides the exponential delay. One delay is capped at 30 seconds and total waiting per invocation at 60 seconds.
- Retries happen only for the failed LLM request and only before visible output has been emitted. Once text or visible reasoning has been streamed, an error is propagated instead of duplicating output.
- Retry attempts are written to execution logs. In `debug_mode`, model/provider errors also print traceback details to the response before the final exception is raised.
- Exhausted or non-retryable LLM errors are raised so Dify's native node error handling (for example, the error branch) works. Individual tool errors are returned to the model as `Tool error: ...` observations and do not fail the node.
- `show_reasoning=false` hides `<think>...</think>` blocks from streamed output, including tags split across chunks. The raw response with reasoning is still kept in the assistant history.
- Before the model call, `history_prompt_messages` is sanitized to text only. Document, image, audio and video content blocks are removed while text parts and message order are preserved. Messages with no text and no tool calls are dropped.

## Custom Skills Configuration

You can define custom skills directly in the Dify interface using SKILL.md frontmatter format. This allows you to add new skills without modifying the plugin package.

### Custom Skill Format

```text
---
name: translation-helper
description: Helps translate text between languages
triggers: translate, 翻译, translation
priority: 5
category: language
---
# Translation Helper

When the user asks for translation:
1. Identify the source and target languages
2. Provide accurate translations
3. Explain any nuances or alternative translations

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

### Custom Skill Fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | string | Yes | Unique identifier for the skill |
| `description` | string | Yes | Brief description of the skill |
| `triggers` | list | Keyword mode only | Keywords that activate this skill; optional when `auto_skill_selection=true` |
| `priority` | int | No | Higher priority skills are selected first (default: 0) |
| `category` | string | No | Optional category for organization |
| `instructions` | string | Yes | Detailed instructions for the LLM |
| `allowed_tools` | list or comma-separated string | No | External tools permitted while this skill is active |

## Development

### Project Structure

```
dify-agent-skill-plugin/
├── manifest.yaml           # Plugin manifest
├── main.py                 # Entry point
├── requirements.txt        # Dependencies
├── provider/
│   └── agent_skill.yaml    # Agent provider config
├── strategies/
│   ├── skill_agent.yaml    # Strategy definition
│   ├── skill_agent.py      # Strategy implementation
│   ├── retries.py          # Retry classification and backoff helpers
│   └── streaming.py        # Content extraction and reasoning filter
└── skills/
    ├── __init__.py
    ├── base.py             # Skill base classes
    └── loader.py           # Skill registry, parser and keyword matching
```

### Running Tests

```bash
# Run unit tests
pytest tests/

# Run with coverage
pytest --cov=skills tests/
```

The test suite includes SDK-backed strategy tests with a fake model/tool session. It runs with the pinned SDK 0.7.1 and does not call external services.

## Requirements

- Python 3.12+
- Dify Plugin SDK
- PyYAML
- Pydantic

## License

MIT License

## Contributing

Contributions are welcome! Please feel free to submit issues and pull requests.

### Adding New Skills

Define skills in the `custom_skills` field of the strategy in Dify, using a `SKILL.md` frontmatter block for each skill. No plugin repackaging is required to add or change skills.
