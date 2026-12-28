# RunAnyAgent

Run Codex or Claude Code in a fresh Blaxel, Daytona, or Docker sandbox. Collect the main session as a validated [ATIF](https://atif.harborframework.com/) file and delete the sandbox.

## Quick start

Python 3.12 or 3.13 and [uv](https://docs.astral.sh/uv/) are recommended. From this directory, run `uv sync`. Set credentials in your shell for one agent and one sandbox.

| Choice | Required configuration |
| --- | --- |
| Codex | `CODEX_API_KEY` or `OPENAI_API_KEY` |
| Claude Code | `ANTHROPIC_API_KEY` |
| Blaxel (default) | `BL_WORKSPACE` and `BL_API_KEY`, or a configured Blaxel SDK login |
| Daytona | `DAYTONA_API_KEY` with access to Daytona v2 Linux sandboxes |
| Docker | Docker CLI and a running engine with Linux containers |

```sh
uv run raa run --sandbox blaxel --agent codex \
  --prompt "Run pwd and report the result." \
  --output trajectory.atif.jsonl

uv run atif validate trajectory.atif.jsonl
```

## Workspace

| CLI | Python | Starting directory inside the sandbox |
| --- | --- | --- |
| Omit `--workspace` | Omit `workspace` | Empty |
| `--workspace ./my-project` | `workspace="./my-project"` | Copy of your local directory, including uncommitted changes |
| `--workspace https://github.com/org/project.git` | `workspace="https://github.com/org/project.git"` | Shallow clone of a public repository |

Local uploads follow `.gitignore` files inside the selected directory. They skip symlinks, special files, `.git`, `.venv`, `node_modules`, `__pycache__`, `.env`, `.env.*`, `.ssh`, `.aws`, `.npmrc` and `.netrc`. Review the directory for other secrets before uploading. Changes stay in the sandbox and are discarded after collection. The older `--repo` and `repo=` names still accept HTTPS URLs.

Omit `--model` to use the agent's default. Use the agent's own model identifier when overriding it.

```sh
uv run raa run --sandbox daytona --agent claude-code \
  --workspace https://github.com/pallets/flask.git \
  --prompt "Find the route decorator and explain how it registers a view." \
  --timeout 300 --output route.json
```

Use `--sandbox docker` for a local container. Cloud sandboxes and inference may incur charges. Each invocation installs the latest npm release of the selected CLI inside the sandbox. The sandbox needs network access for installation, cloning and inference.

## Python

```python
import asyncio
from runanyagent import run

async def main():
    trajectory = await run(
        agent="codex",
        sandbox="blaxel",
        workspace="./my-project",
        prompt="Create hello.py, run it and summarize the output.",
        timeout=300,
    )
    trajectory.save("hello.atif.jsonl")

asyncio.run(main())
```

The CLI defaults to `trajectory.atif.jsonl`. The SDK exposes the same self-contained ATIF v2 bytes as `trajectory.data`. Saving to a name ending in `.json` converts to ATIF v1.8, which can lose v2-only metadata. Saving replaces an existing destination. Separate subagent session files, repository changes and native logs are discarded.

The agent timeout is in seconds and defaults to 600. Setup has a separate five-minute budget. On an agent failure or timeout, the runner tries to recover complete session records before teardown. The CLI exits nonzero and saves a recovered file with `.partial` before the extension. In Python, catch `runanyagent.RunError` and check `exc.trajectory`. An early failure may leave no trajectory.

## Credentials and isolation

The agent runs unattended with permission prompts disabled inside the disposable sandbox. Only use repositories and prompts you trust with the agent's credentials. The agent can read its environment and use the network. Use scoped keys. To explicitly pass additional variables, repeat `--env NAME` or provide `env={"NAME": "value"}` in Python. Treat trajectories as sensitive because they can contain source code, prompts and tool output.

## Development

`uv run pytest -q` runs offline tests with simulated sandbox calls and real ATIF conversion. To try conversion without credentials, run `uv run atif convert --from codex tests/codex.jsonl -o trajectory.atif.jsonl`.
