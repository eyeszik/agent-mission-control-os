"""The UCPO sandbox must expose /etc/alternatives read-only.

Debian and Ubuntu resolve some shared libraries through /etc/alternatives
(ffmpeg links libblas.so.3 and liblapack.so.3 that way). Without the mount those
symlinks dangle inside the chroot and every sandboxed media tool fails to start.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from services.langgraph.agency.ucpo import sandbox

ALTERNATIVES = Path("/etc/alternatives")


@pytest.fixture
def node_modules(tmp_path, monkeypatch):
    """wrap() always binds the workspace node_modules; a backend-only checkout has none."""
    for name in ("ROOT_NODE_MODULES", "WEB_NODE_MODULES"):
        path = tmp_path / "nm" / name
        path.mkdir(parents=True)
        monkeypatch.setattr(sandbox, name, path)


@pytest.mark.skipif(not ALTERNATIVES.is_dir(), reason="host has no /etc/alternatives")
@pytest.mark.usefixtures("node_modules")
def test_wrap_binds_etc_alternatives_read_only(tmp_path):
    argv = sandbox.wrap(["true"], cwd=tmp_path, home=tmp_path / "home", node="/usr/bin/true", timeout_s=5)
    script = argv[-1]
    root = tmp_path / "home" / ".amc-sandbox-root"
    target = f"{root}/etc/alternatives"
    assert f"mount --bind /etc/alternatives {target}" in script
    assert f"mount -o remount,bind,ro,nosuid,nodev {target}" in script


@pytest.mark.usefixtures("node_modules")
def test_system_dirs_missing_on_a_host_are_not_mounted(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "_SYSTEM_DIRS", (*sandbox._SYSTEM_DIRS, "/amc-no-such-system-dir"))
    argv = sandbox.wrap(["true"], cwd=tmp_path, home=tmp_path / "home", node="/usr/bin/true", timeout_s=5)
    assert "/amc-no-such-system-dir" not in argv[-1]


def test_ffmpeg_starts_inside_the_sandbox(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("NOT_RUN: ffmpeg unavailable")
    isolation = sandbox.probe_isolation()
    if not isolation.available:
        pytest.skip("NOT_RUN: sandbox unavailable: " + "; ".join(isolation.reasons))
    (tmp_path / "home").mkdir()
    argv = sandbox.wrap([ffmpeg, "-hide_banner", "-version"], cwd=tmp_path, home=tmp_path / "home",
                        node=isolation.node or "/usr/bin/true", timeout_s=30)
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr[-600:]
    assert "ffmpeg version" in proc.stdout
