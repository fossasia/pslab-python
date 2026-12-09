"""Exercise the udev installer without hardware or administrator permissions."""

from pathlib import Path

import pytest

from pslab import cli


@pytest.mark.parametrize(
    ("platform_name", "uid", "force", "has_access", "should_install"),
    [
        ("Linux", 0, False, True, True),
        ("Linux", 1000, False, True, False),
        ("Linux", 1000, True, True, True),
        ("Linux", 1000, False, False, True),
        ("Windows", 1000, True, False, False),
    ],
)
def test_install_udev_rule(
    monkeypatch, platform_name, uid, force, has_access, should_install
):
    monkeypatch.setattr(cli.platform, "system", lambda: platform_name)
    monkeypatch.setattr(cli.os, "geteuid", lambda: uid, raising=False)

    def check_serial_access():
        if not has_access:
            raise PermissionError

    copies = []

    def record_copy(source, destination):
        copies.append((source, destination))

    monkeypatch.setattr(
        cli, "_check_serial_access_permission", check_serial_access, raising=False
    )
    monkeypatch.setattr(cli.shutil, "copyfile", record_copy)

    cli.cmdline(["install", "--force"] if force else ["install"])

    assert len(copies) == int(should_install)
    if should_install:
        source, destination = copies[0]
        assert Path(source).is_file()
        assert destination == "/etc/udev/rules.d/99-pslab.rules"
