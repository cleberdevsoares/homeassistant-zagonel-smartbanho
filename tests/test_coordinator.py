"""Unit tests for ZagonelCoordinator."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.zagonel_smartbanho.api import Measure
from custom_components.zagonel_smartbanho.const import (
    CONF_POWER_220V,
    CONF_RESIDENTS,
    EVENT_SHOWER_FINISHED,
    EVENT_SHOWER_STARTED,
)
from custom_components.zagonel_smartbanho.coordinator import (
    Shower,
    ZagonelCoordinator,
    parse_residents,
)
from homeassistant.exceptions import HomeAssistantError


def _make_measure(mid: str, start: datetime, water_l: float = 20.0) -> Measure:
    return Measure(
        id=mid,
        start=start,
        duration_s=300,
        water_l=water_l,
        flow_l_min=4.0,
        temperature_c=38.0,
        target_temperature_c=38.0,
        inlet_temperature_c=23.0,
        voltage_v=220.0,
        power_w=4500.0,
        energy_kwh=0.375,
        cost=0.55,
        incomplete=False,
    )


def _make_entry(options: dict | None = None) -> MagicMock:
    entry = MagicMock()
    entry.entry_id = "01MB469YMW0J3MB38XAVTPK0N5"
    entry.options = options or {}
    return entry


def test_parse_residents_adds_visitor_once() -> None:
    assert parse_residents("") == []
    assert parse_residents("Alice, Bob") == ["Alice", "Bob", "Visitante"]
    assert parse_residents("Alice, visitante") == ["Alice", "visitante"]


def test_shower_mac_formatting_and_custom_live_power() -> None:
    shower = Shower(
        device_id="dev1",
        name="Suite",
        mac="F0:24:F9:09:93:32",
        power_220v=6800,
        chars={"Hw_Id": "F024F9099330"},
        status={"Pw": 65535, "Vi": 220000},
        running=True,
    )
    assert shower.mac_addresses == ["F0:24:F9:09:93:32", "F0:24:F9:09:93:30"]
    assert shower.live_power_w == pytest.approx(6800.0)
    shower.running = False
    assert shower.live_power_w == 0.0


async def test_no_queue_memory_leak_without_db_and_multiple_new_baths(
    fake_hass: MagicMock,
) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(
        return_value=[{"_id": "dev1", "showerName": "Suite", "MAC": "F0:24:F9:09:93:30"}]
    )

    t0 = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 30, 11, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    m0 = _make_measure("m0", t0)
    m1 = _make_measure("m1", t1)
    m2 = _make_measure("m2", t2)

    coordinator = ZagonelCoordinator(
        fake_hass, _make_entry({CONF_POWER_220V: 6800, CONF_RESIDENTS: "Alice"}), api
    )
    await coordinator.async_setup()

    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.now", return_value=t2):
        api.get_measures_since = AsyncMock(return_value=[m0])
        await coordinator._async_update_data()
        assert coordinator.showers["dev1"].last_measure.id == "m0"

        # Two new baths arrive between refreshes: both must fire events, and _queue stays empty (no DB).
        api.get_measures_since = AsyncMock(return_value=[m0, m1, m2])
        await coordinator._async_update_data()

    assert coordinator._queue == []
    finished_events = [
        call.args[1]["id"]
        for call in fake_hass.bus.async_fire.call_args_list
        if call.args[0] == EVENT_SHOWER_FINISHED
    ]
    assert finished_events == ["m1", "m2"]


async def test_month_boundary_fetches_previous_month_tail(fake_hass: MagicMock) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    dec31 = datetime(2026, 12, 31, 23, 55, tzinfo=UTC)
    jan01 = datetime(2027, 1, 1, 0, 5, tzinfo=UTC)
    prev_m = _make_measure("prev", datetime(2026, 12, 31, 20, 0, tzinfo=UTC))
    late_m = _make_measure("late_dec31", dec31)

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()
    coordinator.showers["dev1"].last_measure = prev_m

    api.get_measures_since = AsyncMock(return_value=[late_m])
    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.now", return_value=jan01):
        await coordinator._async_update_data()

    # Fetch window must start before Jan 1 00:00 so Dec 31 23:55 is captured.
    fetch_since = api.get_measures_since.call_args.args[1]
    assert fetch_since < datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    # Monthly total for Jan 2027 stays 0 while last_measure captures the Dec 31 bath.
    assert coordinator.showers["dev1"].month.count == 0
    assert coordinator.showers["dev1"].last_measure.id == "late_dec31"


async def test_preassigned_resident_survives_shower_start(fake_hass: MagicMock) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(
        fake_hass, _make_entry({CONF_RESIDENTS: "Alice"}), api
    )
    await coordinator.async_setup()

    # Pre-assign resident before water starts running
    now = datetime(2026, 12, 30, 14, 0, tzinfo=UTC)
    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.utcnow", return_value=now):
        await coordinator.async_set_resident("dev1", "alice", "good")
        assert coordinator.showers["dev1"].pending_resident == "Alice"

    # Shower starts 1 minute later: pending_resident must be preserved
    with patch(
        "custom_components.zagonel_smartbanho.coordinator.dt_util.utcnow",
        return_value=now + timedelta(minutes=1),
    ):
        coordinator._handle_mqtt_message("dev1", {"Type": "Status", "St": "RUN", "Ts": 38000})

    assert coordinator.showers["dev1"].running is True
    assert coordinator.showers["dev1"].pending_resident == "Alice"
    assert any(
        c.args[0] == EVENT_SHOWER_STARTED for c in fake_hass.bus.async_fire.call_args_list
    )


async def test_midnight_reset_and_shutdown_flush(fake_hass: MagicMock) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()
    coordinator.showers["dev1"].today.count = 3
    coordinator.stats.add(
        "dev1", [_make_measure("m1", datetime(2026, 12, 30, 10, 0, tzinfo=UTC))]
    )

    midnight = datetime(2026, 12, 31, 0, 0, 1, tzinfo=UTC)
    coordinator._handle_midnight(midnight)
    assert coordinator.showers["dev1"].today.count == 0
    assert coordinator.showers["dev1"].day_start == datetime(2026, 12, 31, 0, 0, tzinfo=UTC)

    await coordinator.async_shutdown()
    assert len(coordinator.stats._store.save_calls) == 1


async def test_chars_updates_device_registry_and_send_validates_running(
    fake_hass: MagicMock,
) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()

    fake_reg = MagicMock()
    fake_reg.async_get_device_by_identifier.return_value = SimpleNamespace(
        id="reg-1", sw_version=None, hw_version=None, connections=set()
    )
    with patch("custom_components.zagonel_smartbanho.coordinator.dr.async_get", return_value=fake_reg):
        coordinator._handle_mqtt_message(
            "dev1",
            {
                "Type": "Chars",
                "Fw_Version": "2.6",
                "Hw_Version": "6.6",
                "Hw_Id": "F024F9099330",
            },
        )
    fake_reg.async_get_device_by_identifier.assert_called_once_with(
        ("zagonel_smartbanho", "dev1"), "01MB469YMW0J3MB38XAVTPK0N5"
    )
    fake_reg.async_update_device.assert_called_once()
    kwargs = fake_reg.async_update_device.call_args.kwargs
    assert kwargs["sw_version"] == "2.6"
    assert kwargs["hw_version"] == "6.6"
    assert ("mac", "f0:24:f9:09:93:30") in kwargs["new_connections"]

    # Sending while running raises translated HomeAssistantError
    coordinator.mqtt_connected = True
    coordinator.showers["dev1"].running = True
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_send(coordinator.showers["dev1"], "Preset_1", 38000)
    assert err.value.translation_key == "shower_running"


async def test_chars_stops_running_shower_promptly(fake_hass: MagicMock) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()

    t_start = datetime(2026, 12, 30, 17, 27, 17, tzinfo=UTC)
    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.utcnow", return_value=t_start):
        coordinator._handle_mqtt_message("dev1", {"Type": "Status", "St": "RUN", "Ts": 38000})
    assert coordinator.showers["dev1"].running is True

    # A Chars packet arriving >= 3s after start marks the shower as stopped immediately
    with patch(
        "custom_components.zagonel_smartbanho.coordinator.dt_util.utcnow",
        return_value=t_start + timedelta(seconds=10),
    ):
        coordinator._handle_mqtt_message("dev1", {"Type": "Chars", "Rgb_Mode": 2})
    assert coordinator.showers["dev1"].running is False
    assert "dev1" in coordinator._fetch_timers


async def test_idle_status_populates_live_sensors_and_stops_running(
    fake_hass: MagicMock,
) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()

    coordinator._handle_mqtt_message(
        "dev1",
        {
            "Type": "Status",
            "St": "IDL",
            "Fl": 0,
            "Vi": 217462,
            "Ti": 34521,
            "To": 34937,
            "Ts": 0,
            "Pw": 0,
            "Wi": -55,
        },
    )
    shower = coordinator.showers["dev1"]
    assert shower.running is False
    assert shower.live("Vi") == pytest.approx(217.462)
    assert shower.live("Ti") == pytest.approx(34.521)
    assert shower.live("To") == pytest.approx(34.937)
    assert shower.status["Wi"] == -55


async def test_queued_led_commands_flush_after_shower_stops(
    fake_hass: MagicMock,
) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    await coordinator.async_setup()
    coordinator.mqtt = MagicMock()
    coordinator.mqtt_connected = True
    shower = coordinator.showers["dev1"]
    shower.running = True

    await coordinator.async_send(shower, "Rgb_Color", "#00FFAA", queue_if_running=True)
    await coordinator.async_send(shower, "Rgb_Mode", 2, queue_if_running=True)
    coordinator.mqtt.send_command.assert_not_called()
    assert shower.pending_commands == {"Rgb_Color": "#00FFAA", "Rgb_Mode": 2}

    # Stopping schedules pending flush; running flush sends queued commands and clears queue
    coordinator._set_stopped(shower)
    assert "dev1" in coordinator._pending_flush_timers
    coordinator._flush_pending_commands(shower)
    coordinator.mqtt.send_command.assert_any_call("dev1", "Rgb_Color", "#00FFAA")
    coordinator.mqtt.send_command.assert_any_call("dev1", "Rgb_Mode", 2)
    assert shower.pending_commands == {}


async def test_poll_skips_chars_while_running_and_fetch_timers_cancel_on_measure(
    fake_hass: MagicMock,
) -> None:
    api = MagicMock()
    api.user_id = "u1"
    api.login = AsyncMock()
    api.get_showers = AsyncMock(return_value=[{"_id": "dev1", "showerName": "Suite"}])

    coordinator = ZagonelCoordinator(
        fake_hass, _make_entry({CONF_RESIDENTS: "Alice"}), api
    )
    await coordinator.async_setup()
    coordinator.mqtt = MagicMock()
    coordinator.mqtt_connected = True
    shower = coordinator.showers["dev1"]

    # While running, periodic poll requests status only and never getChars
    shower.running = True
    now = datetime(2026, 12, 30, 19, 15, tzinfo=UTC)
    for _ in range(4):
        coordinator._poll_live_status(now)
    assert coordinator.mqtt.request_status.call_count == 4
    coordinator.mqtt.request_chars.assert_not_called()

    # Once idle, every 4th tick requests getChars
    shower.running = False
    for _ in range(4):
        coordinator._poll_live_status(now)
    assert coordinator.mqtt.request_chars.call_count == 1

    # Resuming a paused bath while awaiting_measure preserves pending_resident past TTL
    shower.awaiting_measure = True
    shower.pending_resident = "Alice"
    shower.pending_set_at = now - timedelta(minutes=20)
    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.utcnow", return_value=now):
        coordinator._mark_running(shower, True)
    assert shower.pending_resident == "Alice"

    # Stopping schedules extended post-bath timers; arriving measure cancels remaining timers
    t0 = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 30, 19, 20, tzinfo=UTC)
    shower.last_measure = _make_measure("m0", t0)
    cancels = [MagicMock(), MagicMock()]
    coordinator._fetch_timers["dev1"] = cancels
    api.get_measures_since = AsyncMock(
        return_value=[shower.last_measure, _make_measure("m1", t1)]
    )
    with patch("custom_components.zagonel_smartbanho.coordinator.dt_util.now", return_value=t1):
        await coordinator._async_update_data()
    assert "dev1" not in coordinator._fetch_timers
    for cancel in cancels:
        cancel.assert_called_once()


async def test_setup_raises_not_ready_on_communication_error(
    fake_hass: MagicMock,
) -> None:
    from custom_components.zagonel_smartbanho.api import ZagonelAuthError, ZagonelError
    from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

    api = MagicMock()
    api.login = AsyncMock(side_effect=ZagonelError("TLS connection failed"))
    coordinator = ZagonelCoordinator(fake_hass, _make_entry(), api)
    with pytest.raises(ConfigEntryNotReady):
        await coordinator.async_setup()

    api.login = AsyncMock(side_effect=ZagonelAuthError("bad password"))
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator.async_setup()
