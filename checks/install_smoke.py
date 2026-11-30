"""Проверить установку готового EXE, запуск и сохранение базы при переустановке."""

import hashlib
import os
import sqlite3
import subprocess
import tempfile
import time
import winreg
from contextlib import closing
from pathlib import Path

from PySide6.QtCore import QStandardPaths

ROOT = Path(__file__).resolve().parents[1]
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\MusicRating.FuryMask_is1"


def file_hash(path: Path) -> bytes:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def shortcut_icon(path: Path) -> Path:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
               "(New-Object -ComObject WScript.Shell).CreateShortcut($env:MUSICRATING_TEST_SHORTCUT).IconLocation")
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                            env={**os.environ, "MUSICRATING_TEST_SHORTCUT": str(path)}, check=True,
                            capture_output=True, encoding="utf-8", timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
    return Path(result.stdout.strip().rsplit(",", 1)[0].strip('"')).resolve()


def main() -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY):
            raise SystemExit("A registered Music Rating installation already exists.")
    except FileNotFoundError:
        pass
    start_menu = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
    desktop = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation))
    shortcuts = [folder / "Music Rating.lnk" for folder in (start_menu, desktop)]
    if any(shortcut.exists() for shortcut in shortcuts):
        raise SystemExit("A Music Rating shortcut already exists.")
    dist = ROOT / "dist"
    setup = dist / "MusicRating-Setup.exe"
    if not setup.is_file():
        raise SystemExit("Build MusicRating-Setup.exe first.")

    log = ROOT / "checks/logs/task54-setup.txt"
    log.parent.mkdir(parents=True, exist_ok=True)
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="release-smoke-", dir=build, ignore_cleanup_errors=True) as temp:
        install = Path(temp) / "program"
        data = Path(temp) / "test-documents"
        env = {**os.environ, "MUSICRATING_DATA_DIR": str(data), "QT_QPA_PLATFORM": "offscreen"}
        silent = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]

        def run_setup() -> None:
            subprocess.run([str(setup), *silent, "/SP-", f"/DIR={install}", f"/LOG={log}"],
                           env=env, check=True, timeout=75, creationflags=subprocess.CREATE_NO_WINDOW)
            icon = install / "music-rating.ico"
            assert file_hash(icon) == file_hash(ROOT / "app/resources" / icon.name)
            for shortcut in shortcuts:
                assert shortcut.is_file(), f"Setup did not create {shortcut}."
                assert shortcut_icon(shortcut) == icon.resolve(), f"Unexpected icon for {shortcut}."

        try:
            run_setup()
            exe = install / "MusicRating.exe"
            assert file_hash(exe) == file_hash(dist / exe.name)
            database = data / "library.db"
            app = subprocess.Popen([str(exe)], cwd=install, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                deadline = time.monotonic() + 25
                while not database.exists() and app.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.2)
                time.sleep(0.75)
                assert app.poll() is None, f"Music Rating exited during startup ({app.returncode})."
                assert database.is_file(), "Music Rating did not create its database during startup."
                with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db:
                    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                    for name in ("albums", "artists"):
                        assert db.execute(f"SELECT count(*) FROM {name}").fetchone() == (0,)
                    assert db.execute("SELECT name FROM sqlite_master WHERE name = 'users'").fetchone() is None
                    with db:
                        db.execute("INSERT INTO meta(key, value) VALUES (?, ?)", ("setup_smoke", "persistent"))
            finally:
                if app.poll() is None:
                    subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"],
                                   capture_output=True, check=True, timeout=10)
                    app.wait(timeout=10)
            shortcuts[-1].unlink()
            run_setup()
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                assert db.execute("SELECT value FROM meta WHERE key='setup_smoke'").fetchone() == ("persistent",)
            print("Setup installed the executable. A clean database was created and survived reinstallation.")
        finally:
            for uninstaller in install.glob("unins*.exe"):
                subprocess.run([str(uninstaller), *silent], check=True, timeout=40,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                break


if __name__ == "__main__":
    main()
