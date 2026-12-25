"""
Music Release Tracker — Launcher

Run this script to start the app. On first run it will:
  1. Create a launcher-only virtual environment (.venv-run/)
  2. Install dependencies from requirements.txt
  3. Start the app and open your browser

On subsequent runs it skips straight to step 3.

Usage:
    python run.py
"""


import os
import subprocess
import shutil
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
# Keep the legacy launcher environment separate from uv's project environment.
VENV_DIR = APP_DIR / ".venv-run"
REQUIREMENTS = APP_DIR / "requirements.txt"
MARKER = VENV_DIR / ".installed"
# pyproject.toml requires Python >= 3.13. A venv built from an older
# interpreter (e.g. a conda 3.10) must be rebuilt, not reused forever.
MIN_PYTHON = (3, 13)

# Detect platform-appropriate paths
if sys.platform == "win32":
    PYTHON = VENV_DIR / "Scripts" / "python.exe"
    PIP = VENV_DIR / "Scripts" / "pip.exe"
else:
    PYTHON = VENV_DIR / "bin" / "python"
    PIP = VENV_DIR / "bin" / "pip"


def create_venv():
    if VENV_DIR.exists() and _venv_python_ok():
        return
    if VENV_DIR.exists():
        print("[*] Existing .venv-run/ uses an unsupported Python; rebuilding it...")
        shutil.rmtree(VENV_DIR, ignore_errors=True)
    print("[*] Creating virtual environment...")
    subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)])
    print("[+] Virtual environment created.\n")


def _venv_python_version():
    """Return the (major, minor, patch) of .venv-run's Python, or None."""
    if not PYTHON.exists():
        return None
    try:
        result = subprocess.run(
            [str(PYTHON), "--version"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    text = (result.stdout or result.stderr).strip()
    if not text.startswith("Python "):
        return None
    try:
        return tuple(int(part) for part in text.split()[1].split(".")[:3])
    except (IndexError, ValueError):
        return None


def _venv_python_ok():
    version = _venv_python_version()
    return version is not None and version[:2] >= MIN_PYTHON


def check_python_version():
    """Fail fast when launched with a Python older than pyproject requires."""
    if sys.version_info[:2] < MIN_PYTHON:
        print(
            f"[!] Python {sys.version_info.major}.{sys.version_info.minor} "
            f"is too old; this project requires Python "
            f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}+.\n"
            "    Install Python 3.13+ (or run `uv sync`) and try again."
        )
        sys.exit(1)


def install_requirements():
    """Install/update requirements if they've changed since last install."""
    current_hash = REQUIREMENTS.read_text().strip()
    if MARKER.exists() and MARKER.read_text().strip() == current_hash:
        return
    print("[*] Installing dependencies...")
    subprocess.check_call(
        [str(PIP), "install", "-q", "-r", str(REQUIREMENTS)],
    )
    MARKER.write_text(current_hash)
    print("[+] Dependencies installed.\n")


def run_app():
    print("[*] Starting Music Release Tracker...\n")
    try:
        subprocess.check_call(
            [str(PYTHON), str(APP_DIR / "app.py"), *sys.argv[1:]],
            cwd=str(APP_DIR),
        )
    except KeyboardInterrupt:
        print("\n[*] Stopped.")


def main():
    os.chdir(str(APP_DIR))

    check_python_version()

    if not REQUIREMENTS.exists():
        print("[!] requirements.txt not found.")
        sys.exit(1)

    create_venv()
    install_requirements()
    run_app()


if __name__ == "__main__":
    main()
