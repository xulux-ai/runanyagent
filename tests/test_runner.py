import json
import sys
import tarfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from atif.errors import UnsupportedFormatError
from atif.validation import validate_bytes

from runanyagent import RunError, Trajectory, cli, run, runner, sandboxes


def log(agent):
    return Path(__file__).with_name(agent + ".jsonl").read_bytes()


@pytest.fixture
def box(monkeypatch):
    fake = AsyncMock()
    fake.closed = False

    @asynccontextmanager
    async def provision(provider, timeout, image=None):
        try:
            yield fake
        finally:
            fake.closed = True

    monkeypatch.setattr(runner, "provision", provision)
    return fake


@pytest.mark.parametrize(
    "agent,key,root",
    [
        ("codex", "OPENAI_API_KEY", ".codex/sessions"),
        ("claude-code", "ANTHROPIC_API_KEY", ".claude/projects"),
    ],
)
async def test_run(agent, key, root, box, tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setenv(key, "secret")
    box.exec.side_effect = ["", "", f"/tmp/raa/{root}/example.jsonl\n"]
    box.read.return_value = log(agent)
    trajectory = await run(
        agent=agent,
        prompt="say 'hello' $(exit)",
        workspace="https://example.com/test.git",
    )
    assert box.closed
    setup, execution, discovery = box.exec.await_args_list
    assert "git clone --depth 1 -- https://example.com/test.git ." in setup.args[0]
    assert not setup.args[1] and not discovery.args[1]
    assert (
        execution.args[1]["CODEX_API_KEY" if agent == "codex" else key] == "secret"
        and "secret" not in execution.args[0]
    )
    assert b"Hello!" in trajectory.data
    for name in ["t.atif.jsonl", "t.json"]:
        path = tmp_path / name
        trajectory.save(path)
        assert not validate_bytes(path.read_bytes())
        if name == "t.json":
            assert json.loads(path.read_bytes())["schema_version"] == "ATIF-v1.8"


def test_cli_timeout_writes_nothing(box, tmp_path, monkeypatch):
    box.exec.side_effect = ["", TimeoutError()]
    monkeypatch.setenv("OPENAI_API_KEY", "key")
    dest = tmp_path / "result.jsonl"
    monkeypatch.setattr(
        sys,
        "argv",
        ["raa", "run", "--agent", "codex", "--prompt", "Hi", "--output", str(dest)],
    )
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert err.value.code == 1 and box.closed
    assert not list(tmp_path.iterdir())
    box.read.assert_not_called()


async def test_missing_log(box):
    box.exec.side_effect = ["", "", ""]
    with pytest.raises(RunError, match="No native session"):
        await run(agent="codex", prompt="Hi", env={"OPENAI_API_KEY": "key"})
    assert box.closed


async def test_main_session(box):
    root = "/tmp/raa/.codex/sessions/"
    box.exec.side_effect = [
        "",
        "",
        root + "rollout-child.jsonl\n" + root + "rollout-main.jsonl",
    ]
    child = (
        log("codex")
        .replace(b'"source":"exec"', b'"source":{"subagent":"other"}')
        .replace(b"Hello!", b"Child!")
    )
    box.read.side_effect = [child, log("codex")]
    result = await run(agent="codex", prompt="Hi", env={"CODEX_API_KEY": "fake"})
    assert b"Hello!" in result.data and b"Child!" not in result.data


async def test_conversion_failure(box, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    box.exec.side_effect = ["", "", "/tmp/raa/.claude/projects/test.jsonl"]
    box.read.return_value = b"{}\n"
    with pytest.raises(RunError, match="ATIF conversion failed"):
        await run(agent="claude-code", prompt="Hi", env={"ANTHROPIC_API_KEY": "fake"})
    assert box.closed and not list(tmp_path.iterdir())


async def test_cleanup_error(monkeypatch):
    monkeypatch.setattr(
        sandboxes,
        "docker",
        AsyncMock(side_effect=[b"ok", RuntimeError("delete failed")]),
    )
    with pytest.raises(RuntimeError, match="agent failed.*delete failed"):
        async with sandboxes.provision("docker", 60):
            raise RuntimeError("agent failed")


async def test_cleanup_error_after_timeout(monkeypatch):
    monkeypatch.setattr(
        sandboxes,
        "docker",
        AsyncMock(side_effect=[b"ok", RuntimeError("delete failed")]),
    )
    with pytest.raises(
        RuntimeError, match=r"^TimeoutError\. Cleanup also failed: delete failed$"
    ):
        async with sandboxes.provision("docker", 60):
            raise TimeoutError()


async def test_setup_failure(box):
    box.exec.side_effect = RuntimeError("clone failed")
    with pytest.raises(RunError, match="clone failed"):
        await run(agent="codex", prompt="Hi", env={"OPENAI_API_KEY": "key"})
    assert box.closed


def test_invalid():
    with pytest.raises(UnsupportedFormatError):
        Trajectory.from_log(b"{}\n", "codex")


async def test_blaxel(monkeypatch):
    from blaxel.core import SandboxInstance

    instance = AsyncMock()
    instance.process.wait.return_value = MagicMock(exit_code=0, stdout="ok")
    create = AsyncMock(return_value=instance)
    delete = AsyncMock()
    monkeypatch.setattr(SandboxInstance, "create", create)
    monkeypatch.setattr(SandboxInstance, "delete", delete)
    async with sandboxes.provision("blaxel", 60, "sandbox/test:latest") as box:
        assert create.await_args.args[0]["image"] == "sandbox/test:latest"
        assert await box.exec("echo ok", {}, 10) == "ok"
        await box.upload(Path("local"), "remote")
        await box.read("file")
    instance.wait.assert_not_called()
    instance.fs.write_binary.assert_awaited_once_with("remote", "local")
    instance.fs.read_binary.assert_awaited_once_with("file")
    delete.assert_awaited_once_with(create.await_args.args[0]["name"])


async def test_daytona(monkeypatch):
    from unittest.mock import create_autospec

    import daytona
    from daytona.v2.daytona import AsyncDaytona
    from daytona.v2.sandbox import AsyncSandbox

    client = MagicMock()
    client.__aenter__.return_value = client
    client.v2 = create_autospec(AsyncDaytona, instance=True)
    instance = create_autospec(AsyncSandbox, instance=True)
    instance.fs = AsyncMock()
    client.v2.create.return_value = instance
    instance.exec.return_value = MagicMock(exit_code=1, stderr="secret failed")
    monkeypatch.setattr(daytona, "AsyncDaytona", lambda: client)
    with pytest.raises(RuntimeError, match=r"\*\*\* failed"):
        async with sandboxes.provision("daytona", 60) as box:
            await box.upload(Path("local"), "remote")
            await box.exec("false", {"TOKEN": "secret"}, 10)
    instance.fs.upload_file.assert_awaited_once_with(Path("local"), "remote")
    instance.delete.assert_awaited_once()


async def test_docker(monkeypatch):
    docker = AsyncMock(return_value=b"done")
    monkeypatch.setattr(sandboxes, "docker", docker)
    async with sandboxes.provision("docker", 60) as box:
        assert await box.exec("true", {"TOKEN": "secret"}, 30) == "done"
        assert await box.read("file") == b"done"
        await box.upload(Path("local"), "remote")
        docker.assert_awaited_with("cp", "local", f"{box.name}:remote")
    assert "secret" not in docker.await_args_list[1].args
    assert docker.await_args.args[:2] == ("rm", "--force")


def test_tool_result():
    trajectory = Trajectory.from_log(log("codex"), "codex")
    actions = [
        action
        for record in map(json.loads, trajectory.data.splitlines())
        for action in record.get("step", {}).get("actions", [])
    ]
    assert actions[0]["name"] == "exec_command"
    assert actions[0]["arguments"] == {"cmd": "echo hello"}
    assert actions[0]["output"][0]["text"] == "hello from shell"


async def test_local_workspace(box, tmp_path):
    project = tmp_path / "my project"
    folder = project / "src"
    folder.mkdir(parents=True)
    (project / ".gitignore").write_text("*.log\n")
    (folder / ".gitignore").write_text("!keep.log\n*.tmp\n")
    for name in [
        "keep.log",
        "secret.log",
        "secret.tmp",
        ".env",
        ".env.local",
        ".npmrc",
        "code.py",
    ]:
        (folder / name).write_text("data")
    previous = Trajectory.from_log(log("codex"), "codex")
    previous.save(project / "trajectory.atif.jsonl")
    previous.save(folder / "custom.json")
    (project / "link").symlink_to(tmp_path)
    for name in (".git", "node_modules", ".ssh"):
        (project / name).mkdir()
        (project / name / "secret").write_text("secret")

    def inspect_archive(local, remote):
        assert remote.startswith("/tmp/")
        with tarfile.open(local) as archive:
            assert set(archive.getnames()) == {
                ".gitignore",
                "src",
                "src/.gitignore",
                "src/keep.log",
                "src/code.py",
            }
            archive.extractall(tmp_path / "copy", filter="data")

    box.upload.side_effect = inspect_archive
    box.exec.side_effect = ["", "", "", "/tmp/raa/.codex/sessions/rollout-main.jsonl"]
    box.read.return_value = log("codex")
    await run(
        agent="codex", prompt="Hi", workspace=project, env={"CODEX_API_KEY": "fake"}
    )
    assert (tmp_path / "copy/src/code.py").read_text() == "data"
    assert "tar -xzf" in box.exec.await_args_list[1].args[0]
    assert not box.upload.await_args.args[0].exists()


@pytest.mark.parametrize(
    "args",
    [
        {"workspace": "http://example.com/a"},
        {"workspace": "https://user@example.com/a"},
        {"workspace": "missing-dir-raa-test"},
    ],
)
async def test_reject_workspace_before_provision(args, box):
    with pytest.raises(ValueError):
        await run(agent="codex", prompt="Hi", env={"CODEX_API_KEY": "fake"}, **args)
    box.exec.assert_not_called()


def test_cli_workspace(box, tmp_path, monkeypatch):
    dest = tmp_path / "result.jsonl"
    box.exec.side_effect = ["", "", "/tmp/raa/.codex/sessions/rollout-main.jsonl"]
    box.read.return_value = log("codex")
    monkeypatch.setenv("CODEX_API_KEY", "fake")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "raa",
            "run",
            "--agent",
            "codex",
            "--prompt",
            "Hi",
            "--workspace",
            "https://example.com/a",
            "--output",
            str(dest),
        ],
    )
    cli.main()
    assert (
        "git clone --depth 1 -- https://example.com/a ."
        in box.exec.await_args_list[0].args[0]
    )
    assert dest.is_file()


@pytest.mark.parametrize("agent", ["codex", "claude-code"])
def test_unicode_separators_preserve_messages(agent):
    prompt = "First\u2028second\u2029third\x85fourth"
    native = log(agent).replace(b"Say hello", prompt.encode())
    trajectory = Trajectory.from_log(native, agent)
    steps = [
        r["step"]
        for r in map(json.loads, trajectory.data.splitlines())
        if r["type"] == "step"
    ]
    assert any(
        s["source"] == "user" and s["content"][0]["text"] == prompt for s in steps
    )
    assert b"Hello!" in trajectory.data
