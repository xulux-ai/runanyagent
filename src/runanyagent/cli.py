import argparse
import asyncio
import os
import sys
from pathlib import Path

from atif.errors import AtifError

from .agents import AGENTS
from .runner import RunError, run


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


async def run_samples(samples: int, concurrency: int, output: Path | None, **args):
    if samples == 1:
        dest = output or Path("trajectory.atif.jsonl")
        trajectory = await run(**args)
        trajectory.save(dest)
        print(dest)
        return

    directory = output or Path("trajectories")
    directory.mkdir(parents=True, exist_ok=True)
    width = max(3, len(str(samples)))
    paths = [directory / f"{i:0{width}d}.atif.jsonl" for i in range(1, samples + 1)]
    for path in paths:
        if path.exists():
            raise ValueError(f"{path} already exists. Choose another output directory.")

    slots = asyncio.Semaphore(concurrency)

    async def sample(path):
        async with slots:
            try:
                trajectory = await run(**args)
                await asyncio.to_thread(trajectory.save, path)
                print(path, flush=True)
                return True
            except (AtifError, ValueError, OSError, RunError) as exc:
                print(f"raa: {path}: {exc}", file=sys.stderr)
                return False

    results = await asyncio.gather(*(sample(path) for path in paths))
    failed = results.count(False)
    if failed:
        raise RunError(f"{failed} of {samples} samples failed")


def main():
    parser = argparse.ArgumentParser(prog="raa")
    cmd = parser.add_subparsers(required=True).add_parser(
        "run", help="Run an agent and collect ATIF"
    )
    cmd.add_argument("--agent", choices=AGENTS, required=True)
    cmd.add_argument(
        "--sandbox", choices=["blaxel", "daytona", "docker"], default="blaxel"
    )
    cmd.add_argument("--prompt", required=True)
    cmd.add_argument("--model")
    cmd.add_argument(
        "-k",
        "--n-samples",
        type=positive,
        default=1,
        help="Independent runs (default: 1)",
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
        help="Single output file (.json for ATIF v1.8) or directory for multiple samples",
    )
    args = vars(parser.parse_args())
    samples = args.pop("n_samples")
    concurrency = args.pop("n_concurrent")
    try:
        args["env"] = {key: os.environ[key] for key in args["env"]}
        asyncio.run(run_samples(samples, concurrency, **args))
    except (AtifError, KeyError, ValueError, OSError, RunError) as exc:
        parser.exit(1, f"raa: {exc}\n")
