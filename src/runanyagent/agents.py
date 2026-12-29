import json
import re
import shlex
from dataclasses import dataclass
from uuid import uuid4

from .sandboxes import Sandbox

HOME = "/tmp/raa"
WORK = HOME + "/work"

# Install outside the checkout, before exposing model credentials.
BOOTSTRAP = """
if ! command -v npm >/dev/null || ! command -v git >/dev/null; then
    if command -v apk >/dev/null; then
        apk add --no-cache git nodejs npm ca-certificates
    elif command -v apt-get >/dev/null; then
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git nodejs npm ca-certificates
    else
        echo 'Image needs git and npm' >&2
        exit 1
    fi
fi
mkdir -p /tmp/raa/work /tmp/raa/.codex
if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 20 ? 1 : 0)'; then
    npm install --prefix /tmp/raa node@22
    export PATH="/tmp/raa/node_modules/.bin:$PATH"
fi
"""


def as_user(command: str):
    script = f'set -e; export HOME={HOME} CODEX_HOME={HOME}/.codex CLAUDE_CONFIG_DIR={HOME}/.claude PATH="{HOME}/node_modules/.bin:$PATH"; cd {WORK}; {command}'
    return f"""if [ "$(id -u)" = 0 ]; then
    exec su -s /bin/sh -m -c {shlex.quote(script)} nobody
else
    exec sh -ec {shlex.quote(script)}
fi"""


@dataclass(frozen=True)
class Agent:
    name: str
    package: str
    key: str

    async def install(self, box: Sandbox, repo: str | None):
        binary = "codex" if self.name == "codex" else "claude"
        version = self.package.rsplit("@", 1)[1]
        script = (
            BOOTSTRAP
            + f"""
if ! {binary} --version 2>/dev/null | tr ' ' '\\n' | grep -Fxq '{version}'; then
    npm install --no-audit --no-fund --prefix {HOME} {self.package}
fi
if [ "$(id -u)" = 0 ]; then chown -R nobody {HOME}; fi
"""
        )
        if repo:
            script += as_user(
                shlex.join(["git", "clone", "--depth", "1", "--", repo, "."])
            )
        await box.exec(script, {}, 300)

    def command(self, prompt, model):
        if self.name == "codex":
            cmd = [
                "codex",
                "exec",
                "--dangerously-bypass-approvals-and-sandbox",
                "--skip-git-repo-check",
            ]
            pattern = "rollout-*.jsonl"
            root = HOME + "/.codex/sessions"
        else:
            session = str(uuid4())
            cmd = [
                "claude",
                "-p",
                "--dangerously-skip-permissions",
                "--session-id",
                session,
            ]
            pattern = session + ".jsonl"
            root = HOME + "/.claude/projects"
        if model:
            cmd.extend(["--model", model])
        cmd.extend(["--", prompt])
        return as_user("exec " + shlex.join(cmd) + " > /dev/null"), root, pattern

    async def collect(self, box: Sandbox, root, pattern):
        paths = (
            await box.exec(f"find {root} -type f -name {shlex.quote(pattern)}", {}, 30)
        ).splitlines()
        for path in paths:
            if (
                not path.startswith(root + "/")
                or not re.fullmatch(r"[/a-zA-Z0-9_.-]+", path)
                or ".." in path
            ):
                raise ValueError("Unexpected session path")
            data = await box.read(path)
            if self.name == "claude-code":
                return data
            # A Codex child session has a structured subagent source.
            header = json.loads(data.partition(b"\n")[0])
            if (
                header.get("type") == "session_meta"
                and header["payload"].get("source") == "exec"
            ):
                return data
        raise ValueError("No native session log found")


AGENTS = {
    "codex": Agent("codex", "@openai/codex@0.180.0", "OPENAI_API_KEY"),
    "claude-code": Agent(
        "claude-code", "@anthropic-ai/claude-code@2.1.358", "ANTHROPIC_API_KEY"
    ),
}
