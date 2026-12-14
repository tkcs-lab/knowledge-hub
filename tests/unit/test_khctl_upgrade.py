"""khctl upgrade and rollback (plan 112, 3.11) against a fake docker."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.unit.test_khctl import KHCTL, VERSION, Env  # noqa: F401  (env fixture)
from tests.unit.test_khctl import env as env  # noqa: F401

pytestmark = pytest.mark.unit

NEW = "1.3.0"


@pytest.fixture
def installed(env: Env) -> Env:
    env.configured()
    (env.home / "current").symlink_to(f"releases/{VERSION}")
    (env.home / "khctl").write_text("wrapper\n")
    (env.home / "generated").mkdir()
    (env.home / "generated/compose.env").write_text("KH_BACKUP_KEEP='7'\nCOMPOSE_PROFILES=''\n")
    env.extra.update(FAKE_EXPORT_VERSION=NEW, FAKE_KHCTL_SRC=str(KHCTL))
    return env


def snapshot(home: Path) -> tuple[str, list[str], str]:
    return (
        os.readlink(home / "current"),
        sorted(p.name for p in (home / "releases").iterdir()),
        (home / "khctl").read_text(),
    )


def test_downgrade_refused(installed: Env) -> None:
    r = installed.run("upgrade", "1.0.0")
    assert r.returncode == 2
    assert (
        "upgrade: 1.0.0 is older than the installed 1.2.3; downgrades go through khctl rollback" in r.stderr
    )
    assert installed.calls() == ["compose version --short", "info --format {{.SecurityOptions}}"]


def test_not_a_version_refused(installed: Env) -> None:
    r = installed.run("upgrade", "latest")
    assert r.returncode == 2
    assert "khctl: latest is not a version" in r.stderr


def test_same_version_is_noop(installed: Env) -> None:
    r = installed.run("upgrade", VERSION)
    assert r.returncode == 0
    assert f"upgrade: {VERSION} is already installed" in r.stdout
    assert not any(c.startswith("pull") for c in installed.calls())
    assert not (installed.home / ".khctl.lock").exists()


def test_failed_export_aborts_with_its_own_message(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_FAIL_MATCH="distribution export")
    assert r.returncode == 1
    assert "upgrade: exporting the release from" in r.stderr
    assert "PostgreSQL major" not in r.stderr
    assert snapshot(installed.home) == before
    assert not list((installed.home / "releases").glob(".new-*"))
    assert not (installed.home / ".khctl.lock").exists()


def test_invalid_config_aborts_before_change(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_RENDER_EXIT="2")
    assert r.returncode == 2
    assert snapshot(installed.home) == before
    assert not (installed.home / "releases" / f".new-{NEW}").exists()
    assert not (installed.home / "generated.check").exists()
    assert not (installed.home / ".khctl.lock").exists()
    assert not any("pg_dump" in c for c in installed.calls())
    assert not (installed.home / ".previous").exists()


def test_postgres_major_change_refused(installed: Env) -> None:
    before = snapshot(installed.home)
    r = installed.run("upgrade", NEW, FAKE_PG_MAJOR="17")
    assert r.returncode == 2
    assert (
        "upgrade: PostgreSQL major changes from 16 to 17; this upgrade needs a dump and restore"
        " (see the release notes)" in r.stderr
    )
    assert snapshot(installed.home) == before
    assert not any("pg_dump" in c for c in installed.calls())


def test_upgrade_hints_a_converter_change(installed: Env) -> None:
    hint = "khctl: the converter changes from none to 0.2.0; run"
    r = installed.run("upgrade", NEW, FAKE_CONVERTER_VERSION="0.2.0")
    assert r.returncode == 0, r.stderr
    assert hint in r.stdout
    assert 'run "kh reprocess" as docs/guides/runbook.md says' in r.stdout


def test_upgrade_without_a_converter_change_prints_no_hint(installed: Env) -> None:
    (installed.home / "releases" / VERSION / "VERSIONS.json").write_text(
        '{\n "converter_version": "0.2.0",\n "postgres_major": 16,\n "product": "x"\n}\n'
    )
    r = installed.run("upgrade", NEW, FAKE_CONVERTER_VERSION="0.2.0")
    assert r.returncode == 0, r.stderr
    assert "the converter changes" not in r.stdout
    assert (
        "the converter changes" not in installed.run("upgrade", "1.4.0", FAKE_EXPORT_VERSION="1.4.0").stdout
    )


def test_pre_upgrade_backup_before_switch(installed: Env) -> None:
    r = installed.run("upgrade", NEW)
    assert r.returncode == 0, r.stderr
    calls = installed.calls()
    pull = calls.index(f"current-at-pull releases/{VERSION}")  # the image pull of the upgrade
    dump = calls.index(f"current-at-dump releases/{VERSION}")
    compose_pull = calls.index(f"current-at-compose-pull releases/{NEW}")  # setup of the new release
    assert pull < dump < compose_pull


def test_current_switched_and_setup_run(installed: Env) -> None:
    r = installed.run("upgrade", NEW)
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{NEW}"
    assert (installed.home / "releases" / NEW / "khctl").is_file()
    assert (installed.home / "khctl").read_text().startswith("#!/bin/sh")
    version, archive = (installed.home / ".previous").read_text().splitlines()
    assert version == VERSION
    assert Path(archive).is_file()
    assert archive.endswith("-pre-upgrade.tar.gz")
    assert f"kh-{VERSION}-" in archive
    calls = installed.calls()
    assert any("--profile tools pull" in c for c in calls)
    assert any("distribution bootstrap" in c for c in calls)
    assert not (installed.home / ".khctl.lock").exists()
    assert not (installed.home / "releases" / f".new-{NEW}").exists()


def test_rollback_requires_yes(installed: Env) -> None:
    r = installed.run("rollback")
    assert r.returncode == 2
    assert "repeat with --yes" in r.stderr


def test_rollback_without_previous(installed: Env) -> None:
    r = installed.run("rollback", "--yes")
    assert r.returncode == 2
    assert "khctl: nothing to roll back" in r.stderr
    assert not (installed.home / ".khctl.lock").exists()


def test_rollback_restores_archive(installed: Env) -> None:
    assert installed.run("upgrade", NEW).returncode == 0
    archive = (installed.home / ".previous").read_text().splitlines()[1]
    installed.log.write_text("")
    r = installed.run("rollback", "--yes")
    assert r.returncode == 0, r.stderr
    assert os.readlink(installed.home / "current") == f"releases/{VERSION}"
    calls = installed.calls()
    assert any("pg_restore" in c for c in calls)
    assert any("distribution restore-objects" in c for c in calls)
    assert (installed.home / "backups/kh.yaml.before-restore").is_file()
    assert Path(archive).is_file()
    assert not (installed.home / ".previous").exists()
    assert (installed.home / ".previous.used").is_file()
    assert installed.run("rollback", "--yes").returncode == 2
    assert not (installed.home / ".khctl.lock").exists()


def test_khctl_stays_short() -> None:
    assert len(KHCTL.read_text().splitlines()) <= 560
