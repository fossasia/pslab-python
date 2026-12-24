from unittest.mock import call

import pytest
from serial.tools.list_ports_common import ListPortInfo

import pslab.protocol as CP
from pslab.connection import SerialHandler, autoconnect, detect

VERSION = b"PSLab V6\n"
PORT = "mock_port"
PORT2 = "mock_port_2"
INVALID_PORT = "invalid_port"


@pytest.fixture
def mock_serial(mocker):
    mocker.patch("pslab.connection._serial._check_serial_access_permission")
    serial = mocker.patch("pslab.connection._serial.serial.Serial").return_value
    serial.read.return_value = VERSION
    return serial


@pytest.fixture
def discovery(mocker, mock_serial):
    wlan = mocker.patch("pslab.connection.WLANHandler").return_value
    wlan.connect.side_effect = ConnectionError
    return mocker.patch("pslab.connection.list_ports.grep")


@pytest.fixture
def handler(mock_serial):
    return SerialHandler(PORT)


def test_detect(discovery, mock_serial):
    discovery.return_value = [
        ListPortInfo(device=port) for port in (PORT, INVALID_PORT, PORT2)
    ]
    mock_serial.read.side_effect = [VERSION, b"bad reply", VERSION]

    devices = detect()

    assert [device.port for device in devices] == [PORT, PORT2]
    assert mock_serial.open.call_count == 3
    assert mock_serial.read.call_args_list == [call(len(VERSION))] * 3
    assert mock_serial.close.call_count >= 3


def test_autoconnect_opens_detected_port(discovery, mock_serial):
    discovery.return_value = [ListPortInfo(device=PORT)]

    device = autoconnect()

    assert device.port == PORT
    assert mock_serial.port == PORT
    assert mock_serial.open.call_count == 2
    mock_serial.close.assert_called_once()


def test_autoconnect_with_no_devices(discovery):
    discovery.return_value = []
    with pytest.raises(ConnectionError, match="device not found"):
        autoconnect()


def test_autoconnect_with_multiple_devices(discovery):
    discovery.return_value = [ListPortInfo(device=PORT), ListPortInfo(device=PORT2)]
    with pytest.raises(ConnectionError, match="multiple devices"):
        autoconnect()


def test_disconnect(mock_serial, handler):
    handler.disconnect()
    mock_serial.close.assert_called_once()


def test_connect_closes_port_on_bad_version(mock_serial, handler):
    mock_serial.read.return_value = b""
    with pytest.raises(ConnectionError, match="device not found"):
        handler.connect()
    mock_serial.close.assert_called_once()


@pytest.mark.parametrize("response", [b"PSLab V5\n", b"PSLab V6\n"])
def test_get_version(mock_serial, handler, response):
    mock_serial.read.return_value = response
    assert handler.get_version() == response.decode("utf-8")
    assert mock_serial.write.call_args_list == [call(CP.COMMON), call(CP.GET_VERSION)]
    mock_serial.read.assert_called_once_with(len(VERSION))


def test_get_ack_success(mock_serial, handler):
    mock_serial.read.return_value = CP.Byte.pack(1)
    assert handler.get_ack() == 1


def test_get_ack_timeout(mock_serial, handler):
    mock_serial.read.return_value = b""
    with pytest.raises(TimeoutError):
        handler.get_ack()


@pytest.mark.parametrize("value", [0xFF, b"\xff"])
def test_send_byte(mock_serial, handler, value):
    handler.send_byte(value)
    mock_serial.write.assert_called_once_with(b"\xff")


def test_get_byte(mock_serial, handler):
    mock_serial.read.return_value = b"\xff"
    assert handler.get_byte() == 0xFF
    mock_serial.read.assert_called_once_with(1)
