import asyncio
import os
import re
from pathlib import Path

from . import workspace as workspaces
from .agents import AGENTS
from .sandboxes import provision
from .trajectory import Trajectory


class RunError(RuntimeError):
    """A sandbox, agent, or trajectory collection operation failed."""


async def run(
    *,
    agent: str,
    prompt: str,
    sandbox: str = "blaxel",
    image: str | None = None,
    workspace: str | Path | None = None,
    model: str | None = None,
    timeout: int = 600,
    env: dict[str, str] | None = None,
) -> Trajectory:
    if agent not in AGENTS or not prompt.strip() or timeout <= 0:
        raise ValueError(
            "Expected a supported agent, nonempty prompt and positive timeout"
        )
    if image is not None and (not image.strip() or image.startswith("-")):
        raise ValueError("Invalid image name")
    source = workspaces.resolve(workspace)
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
    stage = "provision"
    try:
        async with provision(sandbox, timeout, image) as box:
            stage = "setup"
            async with asyncio.timeout(310):
                await adapter.install(box, source if isinstance(source, str) else None)
                if isinstance(source, Path):
                    await workspaces.upload(box, source)
            stage = "agent"
            async with asyncio.timeout(timeout + 10):
                await box.exec(command, variables, timeout)
            stage = "collection"
            async with asyncio.timeout(60):
                data = await adapter.collect(box, root, pattern)
            stage = "cleanup"
        stage = "ATIF conversion"
        return await asyncio.to_thread(Trajectory.from_log, data, agent, model)
    except Exception as exc:
        detail = "timed out" if isinstance(exc, TimeoutError) else str(exc)
        raise RunError(f"{sandbox} {stage} failed: {detail}") from exc
