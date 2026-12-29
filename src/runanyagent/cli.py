import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

from atif.errors import AtifError

from .agents import AGENTS
from .runner import RunError, run
from .workspace import resolve


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def load_tasks(path: Path):
    tasks = {}
    with path.open(encoding="utf-8") as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or row.keys() - {
                    "id",
                    "prompt",
                    "workspace",
                }:
                    raise ValueError(
                        "Expected an object with id, prompt and optional workspace"
                    )
                name = row.get("id")
                if not isinstance(name, str) or not re.fullmatch(
                    r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", name
                ):
                    raise ValueError("Expected a filename-safe string id")
                if name.lower() in tasks:
                    raise ValueError(f"Duplicate task id: {name}")
                prompt = row.get("prompt")
                if not isinstance(prompt, str) or not prompt.strip():
                    raise ValueError("Expected a nonempty prompt")
                workspace = row.get("workspace")
                if workspace is not None:
                    if not isinstance(workspace, str) or not workspace.strip():
                        raise ValueError("Expected a workspace directory or HTTPS URL")
                    if "://" not in workspace:
                        workspace = path.parent / Path(workspace).expanduser()
                    workspace = resolve(workspace)
                tasks[name.lower()] = (name, prompt, workspace)
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
    if not tasks:
        raise ValueError(f"{path}: no tasks found")
    return list(tasks.values())


async def run_samples(
    samples: int,
    concurrency: int,
    output: Path | None,
    tasks: Path | None = None,
    prompt: str | None = None,
    workspace: str | None = None,
    **args,
):
    if tasks is None and samples == 1:
        dest = output or Path("trajectory.atif.jsonl")
        trajectory = await run(prompt=prompt, workspace=workspace, **args)
        trajectory.save(dest)
        print(dest)
        return

    directory = output or Path("trajectories")
    if tasks and workspace is not None:
        raise ValueError(
            "Set workspace in each --tasks row instead of using --workspace"
        )
    rows = load_tasks(tasks) if tasks else [(None, prompt, workspace)]
    width = max(3, len(str(samples)))
    jobs = []
    for name, task_prompt, task_workspace in rows:
        folder = directory / name if name and samples > 1 else directory
        for i in range(1, samples + 1):
            stem = name if samples == 1 else f"{i:0{width}d}"
            jobs.append((folder / f"{stem}.atif.jsonl", task_prompt, task_workspace))
    for path, _, _ in jobs:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError(f"{path} already exists. Choose another output directory.")

    slots = asyncio.Semaphore(concurrency)

    async def sample(path, prompt, workspace):
        async with slots:
            try:
                trajectory = await run(prompt=prompt, workspace=workspace, **args)
                await asyncio.to_thread(trajectory.save, path)
                print(path, flush=True)
                return True
            except (AtifError, ValueError, OSError, RunError) as exc:
                print(f"raa: {path}: {exc}", file=sys.stderr)
                return False

    results = await asyncio.gather(*(sample(*job) for job in jobs))
    failed = results.count(False)
    if failed:
        raise RunError(f"{failed} of {len(jobs)} samples failed")


def main():
    parser = argparse.ArgumentParser(prog="raa")
    cmd = parser.add_subparsers(required=True).add_parser(
        "run", help="Run an agent and collect ATIF"
    )
    cmd.add_argument("--agent", choices=AGENTS, required=True)
    cmd.add_argument(
        "--sandbox", choices=["blaxel", "daytona", "docker"], default="blaxel"
    )
    source = cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--prompt")
    source.add_argument(
        "--tasks",
        type=Path,
        help="JSONL file with one id, prompt and optional workspace per task",
    )
    cmd.add_argument(
        "--image", help="Use a trusted sandbox image for the selected provider"
    )
    cmd.add_argument("--model")
    cmd.add_argument(
        "-k",
        "--n-samples",
        type=positive,
        default=1,
        help="Independent runs per task (default: 1)",
    )
    cmd.add_argument(
        "-n",
        "--n-concurrent",
        type=positive,
        default=1,
        help="Maximum simultaneous runs (default: 1)",
    )
    cmd.add_argument(
        "--workspace",
        metavar="DIR_OR_URL",
        help="Local directory or public HTTPS Git URL (default: empty directory)",
    )
    cmd.add_argument(
        "--timeout", type=int, default=600, help="Agent timeout in seconds"
    )
    cmd.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="NAME",
        help="Forward an environment variable",
    )
    cmd.add_argument(
        "--output",
        type=Path,
        help="Single output file (.json for ATIF v1.8) or directory for --tasks or multiple samples",
    )
    args = vars(parser.parse_args())
    samples = args.pop("n_samples")
    concurrency = args.pop("n_concurrent")
    try:
        args["env"] = {key: os.environ[key] for key in args["env"]}
        asyncio.run(run_samples(samples, concurrency, **args))
    except (AtifError, KeyError, ValueError, OSError, RunError) as exc:
        parser.exit(1, f"raa: {exc}\n")
