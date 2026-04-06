# Heretic Agent

A lightweight Python agent shell built around a local LLM endpoint and a small tool registry.

## Project structure

- `main.py` - main application entrypoint
- `requirements.txt` - runtime dependencies
- `pyproject.toml` - optional packaging metadata
- `.gitignore` - ignore runtime and environment files
- `workspace/` - agent work directory (created at runtime)
- `heretic_memory/` - persistent memory log directory (created at runtime)

## Setup

1. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Configure the endpoint if needed:

```bash
export HERETIC_LM_URL=http://127.0.0.1:1234/v1/chat/completions
export HERETIC_MODEL=local-model
```

If you are using an OpenAI-compatible API, also set:

```bash
export HERETIC_LM_KEY=sk-...
```

4. Run the script:

```bash
python main.py
```

## Commands

- `status` - Show current configuration
- `auto limit <n>` - Set maximum auto steps (default: 12)
- `sudo allow` - Enable privileged filesystem access
- `reset` - Clear loop safety state if stuck
- `exit` - Quit the application (Ctrl+C also works)

## Tools

The agent has access to these tools:

- **filesystem**: Unified file operations
  - `{"tool":"filesystem","args":{"action":"create_dir","path":"path/to/dir"}}`
  - `{"tool":"filesystem","args":{"action":"read_file","path":"path/to/file"}}`
  - `{"tool":"filesystem","args":{"action":"write_file","path":"path/to/file","content":"text"}}`
  - `{"tool":"filesystem","args":{"action":"list_dir","path":"path/to/dir"}}`
- **web_search**: Search the web
  - `{"tool":"web_search","args":{"query":"search terms"}}`

## Workspace

The agent works within a sandboxed workspace directory (`./workspace/`) where it has full access to create, modify, and delete files. This is the recommended location for all agent operations.

**Workspace path**: `/home/user/Heretic-Agent/workspace/`

For new projects, use relative paths like:
- `snake_game/` - creates `/home/user/Heretic-Agent/workspace/snake_game/`
- `my_project/` - creates `/home/user/Heretic-Agent/workspace/my_project/`

The agent can also access your home directory (`/home/user/`) with permission, but the workspace is the primary sandboxed environment.

## Agent Mode

When you give a coding or creation task (containing words like "build", "create", "make", "download", "venv", etc.), the agent automatically enters agent mode:

- Tools are automatically trusted (no confirmation prompts)
- The agent iterates through steps until the task is complete
- Maximum 64 steps by default (configurable with `auto limit <n>`)
- Stops on safety conditions or when "TASK COMPLETE" is detected
- More lenient repetition detection for read operations

## Permission Handling

When the agent encounters a permission restriction that can be resolved by enabling sudo mode, it will automatically prompt you for permission to enable it. This allows the agent to access additional directories or perform privileged operations when needed.

## Notes

- The script defaults to `http://127.0.0.1:1234/v1/chat/completions`.
- Use `HERETIC_LM_URL` and `HERETIC_LM_KEY` to point to a different endpoint.
- `workspace/` and `heretic_memory/` are created automatically when the script runs.
- To allow privileged filesystem access, type `sudo allow` and confirm.
- LLM calls now retry up to 3 times with exponential backoff for network issues.
- Timeout increased to 120 seconds per request.
