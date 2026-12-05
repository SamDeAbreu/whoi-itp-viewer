"""Build the standalone desktop app with PyInstaller.

    pip install -r requirements.txt -r requirements-desktop.txt
    python build_exe.py

Output: dist/ITP Viewer/ITP Viewer.exe (Windows) - a folder you can zip and copy to any PC; no Python needed.
GitHub Actions runs this on every push (see .github/workflows/build-desktop.yml).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent
NAME = "ITP Viewer"

args = [
    str(HERE / "desktop.py"),
    "--name", NAME,
    "--windowed",                 # no console window
    "--icon", str(HERE / "icon" / "itp_viewer.ico"),
    "--noconfirm", "--clean",
    "--distpath", str(HERE / "dist"),
    "--workpath", str(HERE / "build"),
    "--specpath", str(HERE / "build"),
    # The app's own stylesheet; Dash serves it from <app folder>/assets
    "--add-data", f"{HERE / 'assets'}{os.pathsep}assets",
    "--add-data", f"{HERE / 'icon'}{os.pathsep}icon",
    # Packages that load JavaScript bundles, data tables or compiled extensions at run time
    "--collect-all", "dash",
    "--collect-all", "plotly",
    "--collect-all", "gsw",
    "--collect-all", "webview",
    "--hidden-import", "app",
    "--hidden-import", "derived",
    "--hidden-import", "itp_data",
    "--paths", str(HERE),
    # Not used by the app; keeps the build smaller
    "--exclude-module", "tkinter",
    "--exclude-module", "matplotlib",
    "--exclude-module", "IPython",
    "--exclude-module", "pytest",
    "--exclude-module", "PyQt5",
    "--exclude-module", "PyQt6",
    "--exclude-module", "PySide6",
]

if __name__ == "__main__":
    PyInstaller.__main__.run(args + sys.argv[1:])
    exe = HERE / "dist" / NAME / (NAME + (".exe" if os.name == "nt" else ""))
    print(f"\nBuilt: {exe}")
