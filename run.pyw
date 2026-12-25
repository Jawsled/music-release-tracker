"""
Music Release Tracker — Click-to-run launcher (no terminal window).

On Windows: double-click this file to start the app.
On Linux/Mac: run with 'pythonw run.pyw' or use the desktop shortcut.

On first run, a small setup window will appear while dependencies install.
On subsequent runs, the browser opens directly.
"""

import os
import subprocess
import shutil
import sys
import threading
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
# Keep the legacy launcher environment separate from uv's project environment.
VENV_DIR = APP_DIR / ".venv-run"
REQUIREMENTS = APP_DIR / "requirements.txt"
MARKER = VENV_DIR / ".installed"
# pyproject.toml requires Python >= 3.13. A venv built from an older
# interpreter (e.g. a conda 3.10) must be rebuilt, not reused forever.
MIN_PYTHON = (3, 13)

if sys.platform == "win32":
    PYTHON = VENV_DIR / "Scripts" / "python.exe"
    PIP = VENV_DIR / "Scripts" / "pip.exe"
else:
    PYTHON = VENV_DIR / "bin" / "python"
    PIP = VENV_DIR / "bin" / "pip"

# Hide subprocess console windows on Windows
CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def needs_setup():
    if not _venv_python_ok():
        return True
    if not MARKER.exists():
        return True
    current = REQUIREMENTS.read_text().strip()
    return MARKER.read_text().strip() != current


def _venv_python_version():
    """Return the (major, minor, patch) of .venv-run's Python, or None."""
    if not PYTHON.exists():
        return None
    try:
        result = subprocess.run(
            [str(PYTHON), "--version"],
            capture_output=True, text=True, timeout=30,
            creationflags=CREATION_FLAGS,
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
        # No console on a .pyw double-click, so use a dialog when possible.
        try:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(
                "Music Release Tracker",
                f"Python {sys.version_info.major}.{sys.version_info.minor} is too old.\n"
                f"This project requires Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+.\n"
                "Install Python 3.13+ (or run `uv sync`) and try again.",
            )
            root.destroy()
        except ImportError:
            print(
                f"[!] Python {sys.version_info.major}.{sys.version_info.minor} "
                f"is too old; this project requires Python "
                f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}+."
            )
        sys.exit(1)


def run_setup():
    if not _venv_python_ok():
        if VENV_DIR.exists():
            shutil.rmtree(VENV_DIR, ignore_errors=True)
        subprocess.check_call(
            [sys.executable, "-m", "venv", str(VENV_DIR)],
            creationflags=CREATION_FLAGS,
        )
    current = REQUIREMENTS.read_text().strip()
    if not MARKER.exists() or MARKER.read_text().strip() != current:
        subprocess.check_call(
            [str(PIP), "install", "-q", "-r", str(REQUIREMENTS)],
            creationflags=CREATION_FLAGS,
        )
        MARKER.write_text(current)


def run_app():
    subprocess.Popen(
        [str(PYTHON), str(APP_DIR / "app.py"), *sys.argv[1:]],
        cwd=str(APP_DIR),
        creationflags=CREATION_FLAGS,
    )


def main():
    os.chdir(str(APP_DIR))

    check_python_version()

    if needs_setup():
        # Show a simple Tk progress window during first-time setup
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("Music Release Tracker")
            root.geometry("350x80")
            root.resizable(False, False)
            label = tk.Label(root, text="Setting up for first run...\nThis only happens once.")
            label.pack(expand=True)

            def setup_then_launch():
                run_setup()
                root.after(0, root.destroy)

            threading.Thread(target=setup_then_launch, daemon=True).start()
            root.mainloop()
        except ImportError:
            # No tkinter available, just run setup silently
            run_setup()

    run_app()


if __name__ == "__main__":
    main()
