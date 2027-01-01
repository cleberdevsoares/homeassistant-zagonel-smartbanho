"""Unit tests for the MQTT-over-WebSockets client."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import paho.mqtt.client as mqtt
import pytest

from custom_components.zagonel_smartbanho.mqtt import ZagonelMqtt


def test_mqtt_message_routing_and_commands(fake_hass: MagicMock) -> None:
    received: list[tuple[str, dict]] = []
    conn_events: list[bool] = []
    client = ZagonelMqtt(
        fake_hass,
        "user-1",
        ["dev1"],
        lambda dev, data: received.append((dev, data)),
        conn_events.append,
        client_id_suffix="abc123",
    )

    paho_mock = MagicMock()
    paho_mock.publish.return_value = SimpleNamespace(rc=mqtt.MQTT_ERR_SUCCESS)
    client._client = paho_mock

    client._handle_connect(paho_mock, None, None, 0)
    assert client.connected is True
    assert conn_events == [True]
    paho_mock.subscribe.assert_called_once_with("dev1_SA", qos=0)
    paho_mock.publish.assert_any_call(
        "user-1", json.dumps({"command": "getChars"})
    )
    paho_mock.publish.assert_any_call(
        "dev1_AS", json.dumps({"command": "getStatus"})
    )

    # Valid message for tracked device
    msg = SimpleNamespace(
        topic="dev1_SA", payload=json.dumps({"Type": "Status", "St": "RUN"}).encode()
    )
    client._handle_message(paho_mock, None, msg)
    assert received == [("dev1", {"Type": "Status", "St": "RUN"})]

    # Ignored unknown device and invalid JSON
    client._handle_message(
        paho_mock, None, SimpleNamespace(topic="other_SA", payload=b'{"Type":"Chars"}')
    )
    client._handle_message(
        paho_mock, None, SimpleNamespace(topic="dev1_SA", payload=b"{bad json")
    )
    assert len(received) == 1

    # Sending command while connected
    client.send_command("dev1", "Preset_1", 38000)
    paho_mock.publish.assert_called_with(
        "dev1_AS", json.dumps({"command": "Preset_1", "value": 38000})
    )

    # Disconnect blocks further commands
    client._handle_disconnect(paho_mock, None)
    assert client.connected is False
    assert conn_events == [True, False]
    with pytest.raises(ConnectionError):
        client.send_command("dev1", "Preset_1", 38000)
