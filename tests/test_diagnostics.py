"""Unit tests for Zagonel Smart Banho diagnostics."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from unittest.mock import MagicMock

from custom_components.zagonel_smartbanho.api import Measure
from custom_components.zagonel_smartbanho.const import (
    CONF_DB_HOST,
    CONF_DB_NAME,
    CONF_DB_PASSWORD,
    CONF_DB_USER,
    CONF_RESIDENTS,
    DOMAIN,
)
from custom_components.zagonel_smartbanho.coordinator import Shower, Totals
from custom_components.zagonel_smartbanho.diagnostics import (
    async_get_config_entry_diagnostics,
    async_get_device_diagnostics,
)
from homeassistant.components.diagnostics import REDACTED
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.device_registry import DeviceEntry


def _make_runtime_entry() -> MagicMock:
    shower = Shower(
        device_id="dev1",
        name="Suite",
        mac="F0:24:F9:09:93:32",
        chars={
            "User_Id": "secret-user-id-123",
            "Fw_Version": "2.6",
            "Hw_Version": "6.6",
            "Hw_Id": "F024F9099330",
            "Wifi_SSID": "MySecretWiFi",
            "Rgb_Mode": 2,
        },
        status={"St": "IDL", "Vi": 217500, "Ti": 30000, "To": 30500, "Wi": -55},
        last_status=datetime(2026, 12, 30, 22, 0, tzinfo=UTC),
        last_measure=Measure(
            id="m1",
            start=datetime(2026, 12, 30, 21, 0, tzinfo=UTC),
            duration_s=411,
            water_l=44.1,
            flow_l_min=6.42,
            temperature_c=31.0,
            target_temperature_c=38.0,
            inlet_temperature_c=30.6,
            voltage_v=210.0,
            power_w=73.0,
            energy_kwh=0.008,
            cost=0.23,
            incomplete=False,
        ),
        today=Totals(count=4, water_l=49.7, energy_kwh=0.016, cost=0.27, duration_s=567),
        month=Totals(count=4, water_l=49.7, energy_kwh=0.016, cost=0.27, duration_s=567),
        pending_resident="Alice",
        pending_commands={"Rgb_Color": "#00FFAA"},
    )

    coordinator = MagicMock()
    coordinator.mqtt_connected = True
    coordinator.last_update_success = True
    coordinator.importing = False
    coordinator.db = object()
    coordinator.db_ok = True
    coordinator._queue = []
    coordinator._fetch_timers = {"dev1": [MagicMock(), MagicMock()]}
    coordinator.power_220v = 7500.0
    coordinator.power_127v = 5500.0
    coordinator.residents = ["Alice", "Visitante"]
    coordinator.api = MagicMock(energy_price=0.85, water_price=0.005)
    coordinator.showers = {"dev1": shower}

    entry = MagicMock()
    entry.entry_id = "entry-123"
    entry.data = {
        CONF_EMAIL: "secret@example.com",
        CONF_PASSWORD: "super-secret-password",
    }
    entry.options = {
        CONF_RESIDENTS: "Alice, Bob",
        CONF_DB_HOST: "192.168.0.50",
        CONF_DB_NAME: "banhos_db",
        CONF_DB_USER: "db_secret_user",
        CONF_DB_PASSWORD: "super-secret-db-password",
    }
    entry.runtime_data = coordinator
    return entry


async def test_config_entry_diagnostics_redacts_secrets(fake_hass: MagicMock) -> None:
    entry = _make_runtime_entry()
    result = await async_get_config_entry_diagnostics(fake_hass, entry)
    serialized = json.dumps(result)

    for secret in (
        "secret@example.com",
        "super-secret-password",
        "super-secret-db-password",
        "db_secret_user",
        "192.168.0.50",
        "F024F9099330",
        "MySecretWiFi",
        "Alice",
        "secret-user-id-123",
    ):
        assert secret not in serialized

    assert result["entry"]["data"][CONF_EMAIL] == REDACTED
    assert result["entry"]["data"][CONF_PASSWORD] == REDACTED
    assert result["entry"]["options"][CONF_DB_PASSWORD] == REDACTED
    assert result["coordinator"]["mqtt_connected"] is True
    assert result["coordinator"]["energy_price"] == 0.85
    assert result["showers"]["dev1"]["chars"]["Hw_Id"] == REDACTED
    assert result["showers"]["dev1"]["chars"]["Wifi_SSID"] == REDACTED
    assert result["showers"]["dev1"]["pending_fetch_timers"] == 2
    assert result["showers"]["dev1"]["last_measure"]["duracao_s"] == 411


async def test_device_diagnostics_returns_matching_shower_and_redacts(
    fake_hass: MagicMock,
) -> None:
    entry = _make_runtime_entry()
    device = DeviceEntry(identifiers={(DOMAIN, "dev1")})
    result = await async_get_device_diagnostics(fake_hass, entry, device)
    serialized = json.dumps(result)

    assert "MySecretWiFi" not in serialized
    assert "F024F9099330" not in serialized
    assert result["shower"]["device_id"] == "dev1"
    assert result["shower"]["chars"]["Fw_Version"] == "2.6"
    assert result["shower"]["status"]["Vi"] == 217500

    missing_device = DeviceEntry(identifiers={(DOMAIN, "unknown")})
    missing_result = await async_get_device_diagnostics(fake_hass, entry, missing_device)
    assert missing_result["shower"] is None
