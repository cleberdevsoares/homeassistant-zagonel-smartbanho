"""Unit tests for entities and config/options flows."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.zagonel_smartbanho.config_flow import (
    PASSWORD_SELECTOR,
    USER_SCHEMA,
    ZagonelConfigFlow,
    ZagonelOptionsFlow,
)
from custom_components.zagonel_smartbanho.const import (
    CONF_POWER_127V,
    CONF_POWER_220V,
    UNIDENTIFIED,
)
from custom_components.zagonel_smartbanho.coordinator import Shower
from custom_components.zagonel_smartbanho.light import ZagonelLed
from custom_components.zagonel_smartbanho.select import (
    SELECTS,
    ZagonelResidentSelect,
    ZagonelSelect,
)
from custom_components.zagonel_smartbanho.sensor import (
    RESIDENT_SENSORS,
    SENSORS,
    ZagonelResidentSensor,
    ZagonelSensor,
)
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, EntityCategory
from homeassistant.exceptions import ServiceValidationError


def test_monetary_sensors_use_hass_currency_and_valid_state_classes(
    fake_hass: MagicMock,
) -> None:
    fake_hass.config.currency = "USD"
    coordinator = MagicMock()
    coordinator.hass = fake_hass
    coordinator.last_update_success = True
    coordinator.db_ok = True
    shower = Shower(
        device_id="dev1",
        name="Suite",
        day_start=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
        month_start=datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
    )

    for desc in SENSORS:
        entity = ZagonelSensor(coordinator, shower, desc)
        if desc.device_class == SensorDeviceClass.MONETARY:
            assert entity.native_unit_of_measurement == "USD"
            assert desc.state_class in (None, SensorStateClass.TOTAL)
        if desc.key in ("today_cost", "month_count", "month_cost", "month_duration"):
            assert desc.state_class == SensorStateClass.TOTAL
            assert entity.last_reset is not None

    for desc in RESIDENT_SENSORS:
        entity = ZagonelResidentSensor(coordinator, shower, "Alice", desc)
        assert desc.state_class == SensorStateClass.TOTAL
        assert entity.last_reset == shower.month_start
        if desc.device_class == SensorDeviceClass.MONETARY:
            assert entity.native_unit_of_measurement == "USD"


async def test_select_rejects_invalid_option(fake_hass: MagicMock) -> None:
    coordinator = MagicMock()
    coordinator.hass = fake_hass
    coordinator.async_send = AsyncMock()
    shower = Shower(device_id="dev1", name="Suite")
    entity = ZagonelSelect(coordinator, shower, SELECTS[0])

    with pytest.raises(ServiceValidationError) as err:
        await entity.async_select_option("nonexistent")
    assert err.value.translation_key == "invalid_option"

    await entity.async_select_option("automatic")
    coordinator.async_send.assert_awaited_once_with(shower, "Control_Mode", 1)


async def test_light_turn_on_and_turn_off(fake_hass: MagicMock) -> None:
    coordinator = MagicMock()
    coordinator.hass = fake_hass
    coordinator.last_update_success = True
    coordinator.mqtt = object()
    coordinator.mqtt_connected = True
    coordinator.async_send = AsyncMock()
    shower = Shower(
        device_id="dev1",
        name="Suite",
        running=True,
        chars={"Rgb_Mode": 1, "Rgb_Color": "#33FFCC"},
    )
    led = ZagonelLed(coordinator, shower, "led")

    assert led._attr_entity_category == EntityCategory.CONFIG
    # Stays available even while running so changes can be queued
    assert led.available is True
    assert led.rgb_color == (51, 255, 204)
    assert led.is_on is False
    assert led.brightness is None

    await led.async_turn_on(rgb_color=(255, 0, 128))
    assert coordinator.async_send.await_count == 2
    coordinator.async_send.assert_any_await(
        shower, "Rgb_Color", "#FF0080", queue_if_running=True
    )
    coordinator.async_send.assert_any_await(
        shower, "Rgb_Mode", 2, queue_if_running=True
    )

    # Queued values are reflected immediately in the UI
    shower.pending_commands["Rgb_Color"] = "#FF0080"
    shower.pending_commands["Rgb_Mode"] = 2
    assert led.is_on is True
    assert led.brightness == 255
    assert led.rgb_color == (255, 0, 128)

    # Turning off restores the previous dynamic mode (temperature = 1) with no error
    coordinator.async_send.reset_mock()
    await led.async_turn_off()
    coordinator.async_send.assert_awaited_once_with(
        shower, "Rgb_Mode", 1, queue_if_running=True
    )


async def test_resident_select_works_while_running_and_idle(fake_hass: MagicMock) -> None:
    coordinator = MagicMock()
    coordinator.hass = fake_hass
    coordinator.last_update_success = True
    coordinator.residents = ["Alice", "Bob", "Visitante"]
    coordinator.async_set_resident = AsyncMock()
    shower = Shower(device_id="dev1", name="Suite", running=True)
    entity = ZagonelResidentSelect(coordinator, shower)

    assert entity.available is True
    assert entity._attr_options == ["Alice", "Bob", "Visitante", UNIDENTIFIED]
    assert entity.current_option == UNIDENTIFIED

    await entity.async_select_option("Alice")
    coordinator.async_set_resident.assert_awaited_once_with("dev1", "Alice", None)

    shower.pending_resident = "Alice"
    assert entity.current_option == "Alice"

    with pytest.raises(ServiceValidationError) as err:
        await entity.async_select_option("Stranger")
    assert err.value.translation_key == "invalid_option"


async def test_config_flow_masks_password_and_supports_reconfigure(
    fake_hass: MagicMock,
) -> None:
    # Ensure password field uses masked PASSWORD TextSelector
    schema_dict = USER_SCHEMA.schema
    pwd_validator = next(v for k, v in schema_dict.items() if str(k) == CONF_PASSWORD)
    assert pwd_validator is PASSWORD_SELECTOR

    flow = ZagonelConfigFlow()
    flow.hass = fake_hass
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "old@example.com", CONF_PASSWORD: "old"}
    flow._reconfigure_entry = entry

    with patch.object(
        flow,
        "_validate",
        AsyncMock(return_value=({"userId": "u1", "showers": [{"_id": "s1"}]}, None)),
    ):
        result = await flow.async_step_reconfigure(
            {CONF_EMAIL: "new@example.com", CONF_PASSWORD: "newpw"}
        )
    assert result["type"] == "abort"
    assert result["data_updates"] == {
        CONF_EMAIL: "new@example.com",
        CONF_PASSWORD: "newpw",
    }


async def test_options_flow_saves_custom_wattage_and_never_exposes_passwords(
    fake_hass: MagicMock,
) -> None:
    import voluptuous as vol

    from custom_components.zagonel_smartbanho.const import (
        CONF_DB_HOST,
        CONF_DB_PASSWORD,
    )

    flow = ZagonelOptionsFlow()
    flow.hass = fake_hass
    flow.config_entry = MagicMock(
        options={CONF_DB_HOST: "db.local", CONF_DB_PASSWORD: "existing-db-password"}
    )

    # Initial options form must never pre-fill stored DB password
    form = await flow.async_step_init()
    assert form["type"] == "form"
    db_pwd_key = next(
        k for k in form["data_schema"].schema if str(k) == CONF_DB_PASSWORD
    )
    assert db_pwd_key.default is vol.UNDEFINED
    assert form["data_schema"].schema[db_pwd_key] is PASSWORD_SELECTOR

    # Leaving DB password empty preserves existing password without echoing it
    with patch(
        "custom_components.zagonel_smartbanho.config_flow.BanhoDB.setup",
        return_value=None,
    ):
        res = await flow.async_step_init(
            {
                CONF_POWER_220V: 6800,
                CONF_POWER_127V: 5500,
                CONF_DB_HOST: "db.local",
                CONF_DB_PASSWORD: "",
            }
        )
    assert res["type"] == "create_entry"
    assert res["data"][CONF_POWER_220V] == 6800
    assert res["data"][CONF_POWER_127V] == 5500
    assert res["data"][CONF_DB_PASSWORD] == "existing-db-password"

    # Reauth and reconfigure forms must never pre-fill the account password either
    cfg_flow = ZagonelConfigFlow()
    cfg_flow.hass = fake_hass
    entry = MagicMock()
    entry.data = {CONF_EMAIL: "user@example.com", CONF_PASSWORD: "secret-account-pw"}
    cfg_flow._reauth_entry = entry
    cfg_flow._reconfigure_entry = entry

    for step in (cfg_flow.async_step_reauth_confirm, cfg_flow.async_step_reconfigure):
        step_form = await step()
        assert step_form["type"] == "form"
        pwd_key = next(
            k for k in step_form["data_schema"].schema if str(k) == CONF_PASSWORD
        )
        assert pwd_key.default is vol.UNDEFINED
        assert step_form["data_schema"].schema[pwd_key] is PASSWORD_SELECTOR


def test_connected_binary_sensor_stays_available_when_rest_poll_fails(
    fake_hass: MagicMock,
) -> None:
    from custom_components.zagonel_smartbanho.binary_sensor import ZagonelConnected

    coordinator = MagicMock()
    coordinator.hass = fake_hass
    coordinator.last_update_success = False
    coordinator.mqtt = object()
    coordinator.mqtt_connected = True
    shower = Shower(device_id="dev1", name="Suite")

    entity = ZagonelConnected(coordinator, shower, "connected")
    assert entity.available is True
    assert entity.is_on is True

    coordinator.mqtt = None
    assert entity.available is False
