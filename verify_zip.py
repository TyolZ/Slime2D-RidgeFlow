# SPDX-FileCopyrightText: 2026 TyolZ
# SPDX-License-Identifier: GPL-3.0-or-later
"""Test this extension in a throwaway profile. Optionally test updating an older ZIP."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
from build_zip import verified_release

if not __debug__:
    raise SystemExit("Run the regression tests with assertions enabled")

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("blender", type=Path)
mode = parser.add_mutually_exclusive_group()
mode.add_argument("--ui", action="store_true", help="Capture the sidebar and native add-on details")
mode.add_argument("--upgrade-from", type=Path, nargs="+", help="Also install over trusted previous ZIPs")
options = parser.parse_args()
archive = verified_release()
print("Source, file list and SHA-256 verified", archive.name)
blender = options.blender.resolve(strict=True)
logs = root / "logs"
logs.mkdir(exist_ok=True)
test = ["-P", str(root / "test_credits.py"), "--", str(archive)]
jobs = [
    ("manifest", ["-c", "extension", "validate", str(archive)]),
    ("credits", test),
    ("project", ["-P", str(root / "test_project.py"), "--", str(archive)]),
]
for older in options.upgrade_from or ():
    jobs.append((f"upgrade_{older.stem}", [*test, str(older.resolve(strict=True))]))
if options.ui:
    jobs = [("sidebar", test), ("preferences", test)]

for name, args in jobs:
    ui = name in {"preferences", "sidebar"}
    with tempfile.TemporaryDirectory(prefix="rf_", dir=logs) as folder:
        env = dict(os.environ, RF_TEST_HOME=folder, RF_TEST_CASE=name, TEMP=folder, TMP=folder, TMPDIR=folder,
                   HOME=folder, USERPROFILE=folder, PYTHONDONTWRITEBYTECODE="1",
                   PYTHONNOUSERSITE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        for var in ("APPDATA", "LOCALAPPDATA", "BLENDER_USER_RESOURCES", "BLENDER_USER_CONFIG",
                    "BLENDER_USER_SCRIPTS", "BLENDER_USER_DATAFILES", "BLENDER_USER_EXTENSIONS"):
            target = Path(folder) / var.lower()
            target.mkdir()
            env[var] = str(target)
        width, height = ("1040", "520") if name == "preferences" else ("720", "820")
        display = ["--window-geometry", "20", "20", width, height,
                   "--enable-event-simulate"] if ui else ["--background"]
        cases = ("project", "restart") if name == "project" else (name,)
        for case in cases:
            env["RF_TEST_CASE"] = case
            startup = [] if case == "restart" else ["--factory-startup"]
            cmd = [str(blender), *display, *startup, "--disable-autoexec",
                   "--offline-mode", "-t", "2", "--python-exit-code", "4", *args]
            info = None
            if os.name == "nt":
                info = subprocess.STARTUPINFO()
                info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                info.wShowWindow = subprocess.SW_HIDE
            log = logs / (case + ".log")
            with log.open("wb") as stream:
                result = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                        stdout=stream, stderr=subprocess.STDOUT, timeout=90,
                                        startupinfo=info, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            data = log.read_bytes()
            try:
                text = data.decode("utf8")
            except UnicodeDecodeError:
                text = data.decode("gb18030", errors="replace")
                log.write_bytes(text.encode("utf8"))
            print(case, text[-1600:])
            if (result.returncode or "Traceback (most recent call last)" in text
                    or (case != "manifest" and "RIDGEFLOW_TEST_OK" not in text)):
                raise SystemExit(f"{case} failed ({result.returncode}), see {log}")
