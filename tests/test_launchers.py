from __future__ import annotations

import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_launcher_scripts_and_release_files():
    start_script = PROJECT_ROOT / "start"
    mac_cmd = PROJECT_ROOT / "Start Simple Game Tracker.command"
    assert start_script.is_file()
    assert mac_cmd.is_file()
    assert not (PROJECT_ROOT / "Start Game Tracker.command").exists()
    for rel in ("start.bat", "LICENSE", "Dockerfile", "compose.yaml", ".github/workflows/ci.yml"):
        assert (PROJECT_ROOT / rel).is_file(), f"Missing {rel}"

    subprocess.run(["bash", "-n", str(start_script), str(mac_cmd)], check=True)

    help_proc = subprocess.run([str(start_script), "--help"], capture_output=True, text=True, check=False)
    assert help_proc.returncode == 0
    for flag in ("--no-open", "--dev", "--demo"):
        assert flag in help_proc.stdout
