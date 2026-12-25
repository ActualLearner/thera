"""Finding installed apps, starting programs, and the environment they get."""

from pathlib import Path

import pytest

from thera.desktop import apps
from thera.desktop.commands import run_command
from thera.desktop.environment import clean_environment
from thera.desktop.model import Snapshot
from thera.errors import StepFailed


def entry(folder: Path, name: str, **fields: str) -> Path:
    fields = {"Type": "Application", "Name": name, "Exec": name.lower(), **fields}
    file = folder / f"{name.lower().replace(' ', '-')}.desktop"
    file.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{key}={value}" for key, value in fields.items()]
    file.write_text("\n".join(["[Desktop Entry]", *lines, "", "[Desktop Action new]", "Name=New"]))
    return file


def test_the_menu_is_read_with_the_users_own_entries_first(tmp_path: Path) -> None:
    mine, system = tmp_path / "mine", tmp_path / "system"
    entry(mine, "Notes", Comment="mine; with 100% = signs")
    entry(system, "Notes", Comment="system")
    entry(system, "Hidden Helper", NoDisplay="true")
    entry(system, "Removed", Hidden="true")
    entry(system, "Web Link", Type="Link")
    entry(system / "kde", "Term", Categories="System;TerminalEmulator;", StartupWMClass="KTerm")
    (system / "broken.desktop").write_text("not a desktop file")
    (system / "gone.desktop").symlink_to("/nonexistent")
    found = apps.scan_apps([mine, system, tmp_path / "missing"])
    assert {key: app.name for key, app in found.items()} == {
        "notes.desktop": "Notes",
        "kde-term.desktop": "Term",
    }
    assert found["notes.desktop"].desktop_file.parent == mine
    assert found["kde-term.desktop"].is_terminal
    assert "kterm" in apps.terminal_classes(found)


def test_an_app_is_found_by_the_name_people_use(tmp_path: Path) -> None:
    for name in ("Firefox Web Browser", "Files", "File Roller"):
        entry(tmp_path, name)
    desktop = Snapshot(apps=apps.scan_apps([tmp_path]))
    names = {
        said: app.name if app else None
        for said in ("firefox", "FILES", "fi", "", "Gimp")
        for app in [desktop.find_app(said)]
    }
    assert names == {
        "firefox": "Firefox Web Browser",
        "FILES": "Files",
        "fi": None,
        "": None,
        "Gimp": None,
    }


async def test_opening_reports_a_failure_but_not_a_long_run() -> None:
    await apps.open_with_desktop("sleep", "1.2", what="It")
    await apps.open_with_desktop("true", what="It")
    with pytest.raises(StepFailed, match="It could not be opened"):
        await apps.open_with_desktop("false", what="It")
    with pytest.raises(StepFailed, match="is missing"):
        await apps.open_with_desktop("/no/such/opener", what="It")


async def test_commands_run_in_the_home_folder_with_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cv.pdf").touch()
    assert await run_command(("ls",), tmp_path) == "cv.pdf"
    with pytest.raises(StepFailed) as failed:
        await run_command(("ls", "nope"), tmp_path)
    assert "No such file" in failed.value.output
    assert "nope" not in str(failed.value)
    with pytest.raises(StepFailed, match="not installed"):
        await run_command(("no-such-program",), tmp_path)
    assert len(await run_command(("seq", "9999"), tmp_path)) < 4100
    monkeypatch.setattr("thera.desktop.commands.TIMEOUT_S", 0.1)
    with pytest.raises(StepFailed, match="took longer"):
        await run_command(("sleep", "5"), tmp_path)


def test_started_programs_do_not_get_our_packaging() -> None:
    packaged = {
        "HOME": "/home/me",
        "APPDIR": "/tmp/.mount_Thera1",
        "APPIMAGE": "/home/me/Thera.AppImage",
        "PATH": "/tmp/.mount_Thera1/usr/bin:/usr/bin:/bin",
        "XDG_DATA_DIRS": "/tmp/.mount_Thera1/usr/share:/usr/share",
        "GTK_PATH": "/tmp/.mount_Thera1/usr/lib/gtk-3.0",
        "LD_LIBRARY_PATH": "/opt/thera/_internal",
        "LD_LIBRARY_PATH_ORIG": "/opt/cuda",
        "THERA_LAUNCHER": "/home/me/Thera.AppImage",
    }
    assert clean_environment(packaged) == {
        "HOME": "/home/me",
        "PATH": "/usr/bin:/bin",
        "XDG_DATA_DIRS": "/usr/share",
        "LD_LIBRARY_PATH": "/opt/cuda",
    }
    bundled = {"_PYI_ARCHIVE_FILE": "/opt/thera", "LD_LIBRARY_PATH": "/opt/thera/_internal"}
    assert clean_environment(bundled) == {}
