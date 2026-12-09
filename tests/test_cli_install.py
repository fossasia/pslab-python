"""Exercise the udev installer without hardware or administrator permissions."""

import sys
from types import SimpleNamespace

import pytest

from pslab import cli
from pslab.connection import _serial


@pytest.fixture
def rules(monkeypatch, tmp_path):
    source_dir = tmp_path / "bundled"
    source_dir.mkdir()
    source = source_dir / "99-pslab.rules"
    source.write_bytes(b"bundled rule\n")
    target = tmp_path / source.name

    monkeypatch.setattr(cli.pslab, "__path__", [str(source_dir)])
    monkeypatch.setattr(cli, "_UDEV_RULE_PATH", target)
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    monkeypatch.setattr(cli.os, "geteuid", lambda: 0, raising=False)

    return source, target


def test_root_installs_missing_rule(rules):
    source, target = rules

    cli.cmdline(["install"])

    assert target.read_bytes() == source.read_bytes()


def test_root_keeps_existing_rule_without_force(rules, capsys):
    _, target = rules
    target.write_bytes(b"customized rule\n")

    cli.cmdline(["install"])

    assert target.read_bytes() == b"customized rule\n"
    assert "already installed" in capsys.readouterr().out


def test_root_can_replace_rule_with_force(rules):
    source, target = rules
    target.write_bytes(b"customized rule\n")

    cli.cmdline(["install", "--force"])

    assert target.read_bytes() == source.read_bytes()


def test_copy_failure_leaves_the_existing_rule_intact(rules, monkeypatch):
    _, target = rules
    target.write_bytes(b"customized rule\n")

    def fail_during_copy(source, destination):
        destination.write(b"incomplete")
        raise OSError("copy interrupted")

    monkeypatch.setattr(cli.shutil, "copyfileobj", fail_during_copy)

    with pytest.raises(OSError, match="copy interrupted"):
        cli.cmdline(["install", "--force"])

    assert target.read_bytes() == b"customized rule\n"
    assert not list(target.parent.glob(".pslab-*"))


def test_rule_created_during_copy_is_preserved(rules, monkeypatch):
    _, target = rules
    copy = cli.shutil.copyfileobj

    def copy_alongside_another_install(source, destination):
        copy(source, destination)
        target.write_bytes(b"other install\n")

    monkeypatch.setattr(cli.shutil, "copyfileobj", copy_alongside_another_install)

    cli.cmdline(["install"])

    assert target.read_bytes() == b"other install\n"
    assert not list(target.parent.glob(".pslab-*"))


def test_unprivileged_user_with_access_does_not_install(rules, monkeypatch, capsys):
    _, target = rules
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cli, "_check_serial_access_permission", lambda: None)

    cli.cmdline(["install"])

    assert not target.exists()
    assert "dialout/uucp" in capsys.readouterr().out


@pytest.mark.parametrize("force", [False, True])
def test_unprivileged_user_is_directed_to_sudo(rules, monkeypatch, force):
    _, target = rules
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)

    def deny_serial_access():
        raise PermissionError

    monkeypatch.setattr(cli, "_check_serial_access_permission", deny_serial_access)

    with pytest.raises(SystemExit, match="sudo pslab install"):
        cli.cmdline(["install", "--force"] if force else ["install"])

    assert not target.exists()


def test_non_linux_does_not_install(rules, monkeypatch):
    _, target = rules
    monkeypatch.setattr(cli.platform, "system", lambda: "Windows")

    cli.cmdline(["install", "--force"])

    assert not target.exists()


@pytest.mark.parametrize("group", ["dialout", "uucp"])
def test_primary_serial_access_group_is_recognized(rules, monkeypatch, group):
    _, target = rules
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cli.os, "getegid", lambda: 20, raising=False)
    monkeypatch.setattr(cli.os, "getgroups", lambda: [1000], raising=False)
    monkeypatch.setitem(
        sys.modules,
        "grp",
        SimpleNamespace(
            getgrgid=lambda gid: SimpleNamespace(
                gr_name=group if gid == 20 else "users"
            )
        ),
    )
    monkeypatch.setattr(_serial.os.path, "isfile", lambda path: False)

    cli.cmdline(["install"])

    assert not target.exists()


@pytest.mark.parametrize(
    ("supplementary_groups", "has_rule", "has_access"),
    [
        ([20, 42424], False, True),
        ([42425], True, True),
        ([42425], False, False),
    ],
)
def test_unmapped_groups_preserve_serial_access_checks(
    rules, monkeypatch, supplementary_groups, has_rule, has_access
):
    _, target = rules
    monkeypatch.setattr(cli.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(cli.os, "getegid", lambda: 42424, raising=False)
    monkeypatch.setattr(
        cli.os, "getgroups", lambda: supplementary_groups, raising=False
    )
    groups = {20: SimpleNamespace(gr_name="dialout")}
    monkeypatch.setitem(
        sys.modules, "grp", SimpleNamespace(getgrgid=groups.__getitem__)
    )
    monkeypatch.setattr(_serial.os.path, "isfile", lambda path: has_rule)

    if has_access:
        cli.cmdline(["install"])
    else:
        with pytest.raises(SystemExit, match="sudo pslab install"):
            cli.cmdline(["install"])

    assert not target.exists()
