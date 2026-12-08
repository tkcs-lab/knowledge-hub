"""``kh daily --every`` (plan 112, 3.13)."""

from __future__ import annotations

import asyncio
import os
import signal

import pytest

from knowledge_hub import cli

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("value", ["59", "604801"])
def test_daily_every_range(value, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["daily", "--every", value])
    assert exc.value.code == 2
    assert "between 60 and 604800" in capsys.readouterr().err


async def test_daily_every_loops(monkeypatch, capsys):
    calls = []

    async def fake_daily(_deps):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom password=hunter2")
        if len(calls) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        return 0

    monkeypatch.setattr(cli, "_daily", fake_daily)
    code = await asyncio.wait_for(cli._daily_every(object(), 0.01), 5)
    assert code == 0
    assert len(calls) == 2
    assert "daily: RuntimeError: boom password=***" in capsys.readouterr().out
