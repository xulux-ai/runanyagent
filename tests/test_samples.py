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
