"""The wrapper script of the export (plan 118, 3.9)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from knowledge_hub.distribution.cli import WRAPPER

pytestmark = pytest.mark.unit

SH = shutil.which("sh")
if SH is None:  # pragma: no cover
    pytest.skip("sh is missing", allow_module_level=True)


def test_wrapper_exports_the_real_directory_through_a_symlink(tmp_path: Path) -> None:
    home = tmp_path / "real"
    release = home / "releases/1.0.0"
    release.mkdir(parents=True)
    (home / "khctl").write_text(WRAPPER)
    (home / "khctl").chmod(0o755)
    (home / "current").symlink_to("releases/1.0.0")
    (release / "khctl").write_text('#!/bin/sh\necho "$KHCTL_HOME"\n')
    (release / "khctl").chmod(0o755)
    link = tmp_path / "bin" / "khctl"
    link.parent.mkdir()
    link.symlink_to(home / "khctl")
    r = subprocess.run(["env", "-i", SH, str(link)], capture_output=True, text=True, check=False)
    assert r.stdout.strip() == str(home)
