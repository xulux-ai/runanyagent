import asyncio
import sys
from unittest.mock import AsyncMock

import pytest

from runanyagent import RunError, Trajectory, cli


def invoke(monkeypatch, *args):
    monkeypatch.setattr(
        sys, "argv", ["raa", "run", "--agent", "codex", "--prompt", "Hi", *args]
    )
    cli.main()


def test_batch(monkeypatch, tmp_path, capsys):
    active = peak = count = 0
    second_saved = asyncio.Event()

    async def run(**kwargs):
        nonlocal active, peak, count
        active += 1
        peak = max(peak, active)
        count += 1
        number = count
        try:
            if number == 1:
                await asyncio.wait_for(second_saved.wait(), 2)
            if number == 3:
                assert (tmp_path / "002.atif.jsonl").read_bytes() == b"2"
                second_saved.set()
                raise RunError("sample failed")
            return Trajectory(str(number).encode())
        finally:
            active -= 1

    monkeypatch.setattr(cli, "run", run)
    with pytest.raises(SystemExit) as err:
        invoke(monkeypatch, "-k", "4", "-n", "2", "--output", str(tmp_path))
    assert err.value.code == 1
    assert count == 4 and peak == 2
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {
        "001.atif.jsonl": b"1",
        "002.atif.jsonl": b"2",
        "004.atif.jsonl": b"4",
    }
    assert "003.atif.jsonl: sample failed" in capsys.readouterr().err


def test_default_directory_and_collision(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    run = AsyncMock(return_value=Trajectory(b"ok"))
    monkeypatch.setattr(cli, "run", run)
    invoke(monkeypatch, "--n-samples", "2", "--n-concurrent", "4")
    assert (tmp_path / "trajectories/002.atif.jsonl").read_bytes() == b"ok"
    with pytest.raises(SystemExit) as err:
        invoke(monkeypatch, "-k", "2")
    assert err.value.code == 1
    assert run.await_count == 2


@pytest.mark.parametrize("flag,value", [("-k", "0"), ("-n", "-1")])
def test_positive_counts(monkeypatch, flag, value):
    with pytest.raises(SystemExit) as err:
        invoke(monkeypatch, flag, value)
    assert err.value.code == 2


def test_manifest(monkeypatch, tmp_path):
    folder = tmp_path / "inputs"
    folder.mkdir()
    workspace = folder / "data"
    workspace.mkdir()
    path = folder / "tasks.jsonl"
    path.write_text(
        '{"id":"first","prompt":"First\u2028line","workspace":"data"}\n'
        '{"id":"second","prompt":"Second","workspace":"https://example.com/a.git"}\n'
        '{"id":"blank","prompt":"Empty"}\n'
    )
    run = AsyncMock(return_value=Trajectory(b"ok"))
    monkeypatch.setattr(cli, "run", run)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "raa",
            "run",
            "--agent",
            "codex",
            "--tasks",
            str(path),
            "--image",
            "sandbox/test:latest",
            "-n",
            "2",
        ],
    )
    cli.main()
    calls = [call.kwargs for call in run.await_args_list]
    assert [c["workspace"] for c in calls] == [
        workspace,
        "https://example.com/a.git",
        None,
    ]
    assert calls[0]["prompt"] == "First\u2028line"
    assert all(c["image"] == "sandbox/test:latest" for c in calls)
    assert sorted(p.name for p in (tmp_path / "trajectories").iterdir()) == [
        "blank.atif.jsonl",
        "first.atif.jsonl",
        "second.atif.jsonl",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        '{"id":"A","prompt":"again"}',
        '{"id":"../x","prompt":"unsafe"}',
        '{"id":"b","prompt":" "}',
        '{"id":"b","prompt":"missing","workspace":"missing"}',
        "invalid",
    ],
)
def test_manifest_preflight(monkeypatch, tmp_path, bad, capsys):
    path = tmp_path / "tasks.jsonl"
    path.write_text('{"id":"a","prompt":"first"}\n' + bad)
    run = AsyncMock()
    monkeypatch.setattr(cli, "run", run)
    monkeypatch.setattr(
        sys, "argv", ["raa", "run", "--agent", "codex", "--tasks", str(path)]
    )
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert err.value.code == 1
    assert "tasks.jsonl:2" in capsys.readouterr().err
    run.assert_not_awaited()


def test_repeated_manifest(monkeypatch, tmp_path):
    path = tmp_path / "tasks.jsonl"
    path.write_text('{"id":"a","prompt":"one"}\n{"id":"b","prompt":"two"}')
    run = AsyncMock(
        side_effect=[
            RunError("failed"),
            Trajectory(b"2"),
            Trajectory(b"3"),
            Trajectory(b"4"),
        ]
    )
    monkeypatch.setattr(cli, "run", run)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "raa",
            "run",
            "--agent",
            "codex",
            "--tasks",
            str(path),
            "-k",
            "2",
            "--output",
            str(tmp_path),
        ],
    )
    with pytest.raises(SystemExit) as err:
        cli.main()
    assert err.value.code == 1 and run.await_count == 4
    assert not (tmp_path / "a/001.atif.jsonl").exists()
    assert (tmp_path / "a/002.atif.jsonl").read_bytes() == b"2"
    assert (tmp_path / "b/001.atif.jsonl").read_bytes() == b"3"
    assert (tmp_path / "b/002.atif.jsonl").read_bytes() == b"4"
