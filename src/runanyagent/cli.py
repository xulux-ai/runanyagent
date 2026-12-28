import argparse
import asyncio
import os
import sys
from pathlib import Path

from atif.errors import AtifError

from .agents import AGENTS
from .runner import RunError, run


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
    inputs = cmd.add_mutually_exclusive_group()
    inputs.add_argument(
        "--workspace",
        metavar="DIR_OR_URL",
        help="Local directory or public HTTPS Git URL (default: empty directory)",
    )
    inputs.add_argument("--repo", help=argparse.SUPPRESS)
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
        default=Path("trajectory.atif.jsonl"),
        help="Use .json for ATIF v1.8",
    )
    args = vars(parser.parse_args())
    dest = args.pop("output")
    try:
        args["env"] = {key: os.environ[key] for key in args["env"]}
        try:
            trajectory = asyncio.run(run(**args))
        except RunError as exc:
            if exc.trajectory:
                partial = dest.with_stem(dest.stem + ".partial")
                exc.trajectory.save(partial)
                print(f"Recovered trajectory: {partial}", file=sys.stderr)
            raise
        trajectory.save(dest)
        print(dest)
    except (AtifError, KeyError, ValueError, OSError, RunError) as exc:
        parser.exit(1, f"raa: {exc}\n")
