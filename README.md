# RunAnyAgent

Run Codex or Claude Code in a fresh Blaxel, Daytona, or Docker sandbox. Collect the main session as a validated [ATIF](https://atif.harborframework.com/) file and delete the sandbox.

The output captures the agent’s messages, tool calls, and results. RunAnyAgent downloads the main session and deletes the sandbox. If you ask an agent to edit files, those changes disappear with the sandbox.

## Install

Use Python 3.12 or 3.13 and Git. Install the CLI and Python SDK directly from GitHub in a virtual environment.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "git+https://github.com/xulux-ai/runanyagent.git"
raa run --help
```

## First run

Set credentials in your shell for one agent and one sandbox. For example, the command below uses Codex and Blaxel, so it needs `OPENAI_API_KEY`, `BL_WORKSPACE`, and `BL_API_KEY` if you use API keys.

| Choice | Required configuration |
| --- | --- |
| Codex | `CODEX_API_KEY` or `OPENAI_API_KEY` |
| Claude Code | `ANTHROPIC_API_KEY` |
| Blaxel (default) | `BL_WORKSPACE` and `BL_API_KEY`, or a configured Blaxel SDK login |
| Daytona | `DAYTONA_API_KEY` with access to Daytona v2 Linux sandboxes |
| Docker | Docker CLI and a running engine with Linux containers |

```sh
raa run --sandbox blaxel --agent codex \
  --prompt "Run pwd and report the result." \
  --output trajectory.atif.jsonl

atif validate trajectory.atif.jsonl
```

## Multiple samples

Use `-k` (`--n-samples`) for the total number of runs and `-n` (`--n-concurrent`) for the maximum running at once. Both default to 1.

```sh
raa run --agent codex --sandbox blaxel --workspace . \
  --prompt "Find and fix the failing test." \
  -k 10 -n 3 --output ./trajectories
```

This starts 10 fresh sandboxes, up to 3 at a time. Each successful sample saves immediately as `001.atif.jsonl` through `010.atif.jsonl`, numbered by submission order. A failed sample leaves a gap. Other runs continue, and the command exits nonzero after all samples finish if any failed.

For multiple samples, `--output` names a directory (default `./trajectories`). Choose a new directory if any numbered output already exists. For a single sample, `--output` names a file as before. Each sample can incur separate sandbox and model charges.

## Different prompts and workspaces

Use `--tasks` in place of `--prompt` and `--workspace`. Create a UTF-8 file named `tasks.jsonl` with one JSON object per line.

```jsonl
{"id":"audit","prompt":"Summarize the attached workbook.","workspace":"./audit/workspace"}
{"id":"review","prompt":"Find the route decorator.","workspace":"https://github.com/pallets/flask.git"}
{"id":"empty","prompt":"Create a Python script that prints hello and run it."}
```

```sh
raa run --tasks tasks.jsonl --agent claude-code --sandbox blaxel \
  -n 3 --output ./traces
```

The first row expects an existing `audit/workspace` folder next to the manifest. Local paths resolve relative to the manifest. Each `id` must be a unique filename-safe string, ignoring case. Each `prompt` must be nonempty. Omit `workspace` for an empty directory. Review manifests before running them because they can select local directories for upload.

This example saves `traces/audit.atif.jsonl`, `traces/review.atif.jsonl`, and `traces/empty.atif.jsonl`. With `-k 2`, each task gets its own directory, such as `traces/audit/001.atif.jsonl` and `traces/audit/002.atif.jsonl`. The concurrency limit applies across the whole batch. Use separate output directories for different agents.

## Workspace

| CLI | Python | Starting directory inside the sandbox |
| --- | --- | --- |
| Omit `--workspace` | Omit `workspace` | Empty |
| `--workspace ./my-project` | `workspace="./my-project"` | Copy of your local directory, including uncommitted changes |
| `--workspace https://github.com/org/project.git` | `workspace="https://github.com/org/project.git"` | Shallow clone of a public repository |

Local uploads follow `.gitignore` files inside the selected directory. They skip recognized ATIF JSON and JSONL files, symlinks, special files, `.git`, `.venv`, `node_modules`, `__pycache__`, `.env`, `.env.*`, `.ssh`, `.aws`, `.npmrc` and `.netrc`. Review the directory for other secrets before uploading. Changes stay in the sandbox and are discarded after collection.

Omit `--model` to use the agent's default. Use the agent's own model identifier when overriding it.

```sh
raa run --sandbox daytona --agent claude-code \
  --workspace https://github.com/pallets/flask.git \
  --prompt "Find the route decorator and explain how it registers a view." \
  --timeout 300 --output route.json
```

Use `--sandbox docker` for a local container. Cloud sandboxes and inference may incur charges. The runner reuses Codex 0.180.0 or Claude Code 2.1.358 if installed, otherwise it installs the pinned CLI from npm. The sandbox needs network access for installation, cloning and inference.

## Prebuilt Blaxel image

For spreadsheet, PDF, presentation, and document tasks, build the [office image](images/blaxel/Dockerfile) once in your Blaxel workspace. It includes both pinned agent CLIs, Python, pandas, openpyxl, python-docx, python-pptx, and PDF tools. From a checkout of this repository with the [Blaxel CLI](https://docs.blaxel.ai/) configured, run the following commands.

```sh
bl push -d images/blaxel --yes
raa run --agent claude-code --sandbox blaxel --image sandbox/runanyagent-office:latest \
  --tasks tasks.jsonl -n 3 --output ./office-traces
```

With Blaxel, the local CLI reads inputs, provisions remote sandboxes, and converts the downloaded logs to ATIF. Agent processes and their tool commands run on Blaxel. There is no fallback to a local agent. You need a model API key even if you already signed into the agent CLI locally.

Use `--image` or Python’s `image=` with a trusted image recognized by your provider. Without it, the runner uses Blaxel’s base image, Daytona’s default, or Docker’s Node image.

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

The CLI defaults to `trajectory.atif.jsonl`. The SDK exposes the same self-contained ATIF v2 bytes as `trajectory.data`. Saving to a name ending in `.json` converts to ATIF v1.8, which can lose v2-only metadata. Saving replaces an existing destination. Separate subagent session files are omitted.

The agent timeout is in seconds and defaults to 600. Setup has a separate five-minute budget. After the agent succeeds, the runner downloads the main session, deletes the sandbox, then converts and validates the trajectory. A failed run raises `RunError` in Python and exits nonzero in the CLI. No backup or partial trajectory is written.

## Credentials and isolation

The agent runs unattended with permission prompts disabled inside the disposable sandbox. Only use repositories and prompts you trust with the agent's credentials. The agent can read its environment and use the network. Use scoped keys. To explicitly pass additional variables, repeat `--env NAME` or provide `env={"NAME": "value"}` in Python. Treat trajectories as sensitive because they can contain source code, prompts and tool output.

## Credits

The [Harbor Framework Team](https://github.com/harbor-framework/harbor) inspired RunAnyAgent’s separation of agents and sandbox providers. See [Harbor’s software citation](https://doi.org/10.5281/zenodo.20953922) for their work on evaluating agents in containers.

The [Agent Trajectory Interchange Format (ATIF)](https://github.com/harbor-framework/atif) grew out of Harbor. RunAnyAgent uses the ATIF contributors’ [Python SDK](https://pypi.org/project/atif/) to parse Codex and Claude Code sessions, convert them to ATIF, and validate the result. RunAnyAgent runs independently of Harbor.

Sandbox support uses the [Blaxel Python SDK](https://github.com/blaxel-ai/sdk-python), [Daytona Python SDK](https://github.com/daytona/clients), and [Docker CLI](https://github.com/docker/cli). [Pathspec](https://github.com/cpburnz/python-pathspec) handles Git ignore patterns.

## Contributing

[Issues](https://github.com/xulux-ai/runanyagent/issues) and pull requests are welcome. Include the agent, sandbox, Python version, and a minimal reproduction. Remove API keys and private session data before posting.

To run the tests and convert a sample log without credentials, install [uv](https://docs.astral.sh/uv/) and run the following commands.

```sh
git clone https://github.com/xulux-ai/runanyagent.git
cd runanyagent
uv sync --locked
uv run pytest -q
uv run atif convert --from codex tests/codex.jsonl -o example.atif.jsonl
uv run atif validate example.atif.jsonl
```

The tests simulate sandbox calls and use the real ATIF SDK. Claude Code has run with real inference on two concurrent GDPval tasks in Blaxel using the office image. Codex has run in Blaxel against a mock endpoint. Real Codex inference in Blaxel and live runs on Daytona and Docker remain unverified.

## License

RunAnyAgent is available under the [MIT License](LICENSE). You can use, modify, and redistribute it, including commercially, with the copyright and permission notice included. Third-party tools, dependencies, and hosted services have their own licenses and terms.
