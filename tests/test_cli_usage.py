"""Verify CLI usage errors and help without connecting a device."""

from unittest.mock import Mock

import pytest

from pslab import cli


@pytest.mark.parametrize("args", [[], ["wave"], ["pwm"]])
def test_missing_subcommand_is_reported_before_connecting(monkeypatch, capsys, args):
    handler = Mock(side_effect=ConnectionError("device not found"))
    monkeypatch.setattr(cli, "SerialHandler", handler)

    with pytest.raises(SystemExit) as error:
        cli.cmdline(args)

    assert error.value.code == 2
    assert "required" in capsys.readouterr().err
    handler.assert_not_called()


@pytest.mark.parametrize("args", [["--help"], ["wave", "--help"], ["pwm", "--help"]])
def test_help_is_available_without_connecting(monkeypatch, capsys, args):
    handler = Mock(side_effect=ConnectionError("device not found"))
    monkeypatch.setattr(cli, "SerialHandler", handler)

    with pytest.raises(SystemExit) as result:
        cli.cmdline(args)

    assert result.value.code == 0
    assert "usage:" in capsys.readouterr().out.lower()
    handler.assert_not_called()
