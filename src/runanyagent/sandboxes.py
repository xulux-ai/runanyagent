"""One isolated sandbox per invocation. All commands run through a POSIX shell."""

import asyncio
import os
import shlex
from contextlib import asynccontextmanager
from pathlib import Path
from sys import exception
from typing import Protocol
from uuid import uuid4


class Sandbox(Protocol):
    async def exec(self, script: str, env: dict[str, str], seconds: int) -> str: ...
    async def upload(self, local: Path, remote: str) -> None: ...
    async def read(self, path: str) -> bytes: ...


def checked(code, stdout, stderr, env):
    if code != 0:
        detail = stderr or stdout or "no diagnostics"
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        for value in env.values():
            if value:
                detail = detail.replace(value, "***")
        raise RuntimeError(f"Command failed (exit {code}): {detail[-1000:]}")
    return stdout


class Blaxel:
    def __init__(self, instance):
        self.instance = instance

    async def exec(self, script, env, seconds):
        name = "cmd-" + uuid4().hex
        process = self.instance.process
        await process.exec(
            {
                "name": name,
                "command": shlex.join(
                    ["timeout", "-k", "3", str(seconds), "sh", "-ec", script]
                ),
                "env": env,
                "keep_alive": True,
                "timeout": seconds + 5,
            }
        )
        result = await process.wait(name, max_wait=(seconds + 5) * 1000)
        return checked(result.exit_code, result.stdout, result.stderr, env)

    async def upload(self, local, remote):
        await self.instance.fs.write_binary(remote, str(local))

    async def read(self, path):
        return await self.instance.fs.read_binary(path)


class Daytona:
    def __init__(self, instance):
        self.instance = instance

    async def exec(self, script, env, seconds):
        result = await self.instance.exec(
            argv=["sh", "-ec", script],
            env=env,
            execution_timeout=seconds,
            timeout=seconds + 5,
        )
        return checked(result.exit_code, result.stdout, result.stderr, env)

    async def upload(self, local, remote):
        await self.instance.fs.upload_file(local, remote)

    async def read(self, path):
        return await self.instance.fs.read_bytes(path)


async def docker(*args, env=None):
    proc = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, **(env or {})},
    )
    try:
        out, err = await proc.communicate()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    return checked(proc.returncode, out, err.decode(errors="replace"), env or {})


class Docker:
    def __init__(self, name):
        self.name = name

    async def exec(self, script, env, seconds):
        flags = [f"--env={key}" for key in env]
        data = await docker(
            "exec",
            *flags,
            self.name,
            "timeout",
            "-k",
            "3",
            str(seconds),
            "sh",
            "-ec",
            script,
            env=env,
        )
        return data.decode(errors="replace")

    async def upload(self, local, remote):
        await docker("cp", str(local), f"{self.name}:{remote}")

    async def read(self, path):
        return await docker("exec", self.name, "cat", path)


async def cleanup(delete):
    # Preserve the original failure if teardown fails too.
    original = exception()
    try:
        await delete
    except Exception as exc:
        if original is None:
            raise
        raise RuntimeError(
            f"{str(original) or type(original).__name__}. Cleanup also failed: {exc}"
        ) from exc


@asynccontextmanager
async def provision(provider: str, timeout: int, image: str | None = None):
    name = "raa-" + uuid4().hex[:16]
    lifetime = timeout + 600
    if provider == "blaxel":
        from blaxel.core import SandboxInstance

        box = await SandboxInstance.create(
            {
                "name": name,
                "image": image or "blaxel/base-image:latest",
                "memory": 4096,
                "ttl": f"{lifetime}s",
            }
        )
        try:
            yield Blaxel(box)
        finally:
            await cleanup(SandboxInstance.delete(name))
    elif provider == "daytona":
        from daytona import AsyncDaytona

        async with AsyncDaytona() as client:
            box = await client.v2.create(
                image,
                name=name,
                user="root",
                persistent=False,
                lifecycle_policy={"timeout_seconds": lifetime, "on_timeout": "delete"},
            )
            try:
                yield Daytona(box)
            finally:
                await cleanup(box.delete())
    elif provider == "docker":
        await docker(
            "run",
            "--detach",
            "--rm",
            "--name",
            name,
            image or "node:22-bookworm",
            "sleep",
            str(lifetime),
        )
        try:
            yield Docker(name)
        finally:
            await cleanup(docker("rm", "--force", name))
    else:
        raise ValueError(f"Unknown sandbox {provider!r}")
