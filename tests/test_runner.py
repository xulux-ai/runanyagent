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
    async def provision(provider, timeout):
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


def test_cli_partial(box, tmp_path, monkeypatch):
    box.exec.side_effect = [
        "",
        TimeoutError(),
        "/tmp/raa/.codex/sessions/rollout-main.jsonl",
    ]
    box.read.return_value = log("codex") + b'{"incomplete":'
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
    assert not dest.exists()
    assert b"Hello!" in (tmp_path / "result.partial.jsonl").read_bytes()


async def test_missing_log(box):
    box.exec.side_effect = ["", RuntimeError("agent failed"), ""]
    with pytest.raises(RunError, match="agent failed.*No native session") as exc:
        await run(agent="codex", prompt="Hi", env={"OPENAI_API_KEY": "key"})
    assert not exc.value.trajectory and box.closed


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
    async with sandboxes.provision("blaxel", 60) as box:
        assert await box.exec("echo ok", {}, 10) == "ok"
        await box.upload(Path("local"), "remote")
        await box.read("file")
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
        {"workspace": ".", "repo": "https://example.com/a"},
        {"repo": "."},
    ],
)
async def test_reject_workspace_before_provision(args, box):
    with pytest.raises(ValueError):
        await run(agent="codex", prompt="Hi", env={"CODEX_API_KEY": "fake"}, **args)
    box.exec.assert_not_called()


@pytest.mark.parametrize("flag", ["--repo", "--workspace"])
def test_cli_workspace(flag, box, tmp_path, monkeypatch):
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
            flag,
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
