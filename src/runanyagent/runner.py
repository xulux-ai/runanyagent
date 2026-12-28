import asyncio
import json
import os
import re
from pathlib import Path

from . import workspace as workspaces
from .agents import AGENTS
from .sandboxes import provision
from .trajectory import Trajectory


class RunError(RuntimeError):
    def __init__(self, message, trajectory=None):
        super().__init__(message)
        self.trajectory = trajectory


async def run(
    *,
    agent: str,
    prompt: str,
    sandbox: str = "blaxel",
    workspace: str | Path | None = None,
    repo: str | None = None,
    model: str | None = None,
    timeout: int = 600,
    env: dict[str, str] | None = None,
) -> Trajectory:
    if agent not in AGENTS or not prompt.strip() or timeout <= 0:
        raise ValueError(
            "Expected a supported agent, nonempty prompt and positive timeout"
        )
    source = workspaces.resolve(workspace, repo)
    adapter = AGENTS[agent]
    variables = dict(env or {})
    for key in variables:
        if (
            not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", key)
            or key.startswith(("DOCKER_", "LD_", "DYLD_"))
            or key
            in {"HOME", "PATH", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "BASH_ENV", "ENV"}
        ):
            raise ValueError(f"Invalid or reserved environment variable {key!r}")
    if agent == "codex":
        variables["CODEX_API_KEY"] = (
            variables.get("CODEX_API_KEY")
            or variables.get("OPENAI_API_KEY")
            or os.getenv("CODEX_API_KEY")
            or os.getenv("OPENAI_API_KEY")
        )
        if not variables["CODEX_API_KEY"]:
            raise ValueError("Set OPENAI_API_KEY or CODEX_API_KEY")
    elif not variables.setdefault(adapter.key, os.getenv(adapter.key, "")):
        raise ValueError(f"Set {adapter.key}")
    command, root, pattern = adapter.command(prompt, model)
    trajectory = None
    failure = None
    try:
        async with provision(sandbox, timeout) as box:
            async with asyncio.timeout(310):
                await adapter.install(box, source if isinstance(source, str) else None)
                if isinstance(source, Path):
                    await workspaces.upload(box, source)
            try:
                async with asyncio.timeout(timeout + 10):
                    await box.exec(command, variables, timeout)
            except TimeoutError:
                failure = TimeoutError(f"Agent timed out after {timeout}s")
            except Exception as exc:  # noqa: BLE001 - collect on any provider failure
                failure = exc
            try:
                async with asyncio.timeout(60):
                    data = await adapter.collect(box, root, pattern)
                if failure and not data.endswith(b"\n") and b"\n" in data:
                    # A killed process can leave an unfinished final record.
                    try:
                        json.loads(data.rsplit(b"\n", 1)[1])
                    except ValueError:
                        data = data.rsplit(b"\n", 1)[0] + b"\n"
                trajectory = await asyncio.to_thread(
                    Trajectory.from_log, data, agent, model
                )
            except Exception as exc:
                if failure:
                    raise RunError(f"{failure}. Collection failed: {exc}") from failure
                raise RunError(f"Collection failed: {exc}") from exc
    except RunError:
        raise
    except Exception as exc:
        raise RunError(f"{sandbox}: {exc}", trajectory) from exc
    if failure:
        raise RunError(str(failure), trajectory) from failure
    return trajectory
