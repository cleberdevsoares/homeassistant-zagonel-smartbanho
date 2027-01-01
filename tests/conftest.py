"""Lightweight Home Assistant test stubs for unit testing custom_components."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
import sys
import types
from typing import Any
from unittest.mock import AsyncMock, MagicMock


def _make_module(name: str) -> types.ModuleType:
    mod = types.ModuleType(name)
    sys.modules[name] = mod
    parts = name.split(".")
    if len(parts) > 1:
        parent = sys.modules[".".join(parts[:-1])]
        setattr(parent, parts[-1], mod)
    return mod


def _install_ha_stubs() -> None:
    if "homeassistant" in sys.modules:
        return

    _make_module("homeassistant")

    # homeassistant.const
    const = _make_module("homeassistant.const")

    class Platform(StrEnum):
        BINARY_SENSOR = "binary_sensor"
        BUTTON = "button"
        LIGHT = "light"
        NUMBER = "number"
        SELECT = "select"
        SENSOR = "sensor"

    class EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class UnitOfTemperature(StrEnum):
        CELSIUS = "°C"

    class UnitOfVolume(StrEnum):
        LITERS = "L"

    class UnitOfVolumeFlowRate(StrEnum):
        LITERS_PER_MINUTE = "L/min"

    class UnitOfEnergy(StrEnum):
        KILO_WATT_HOUR = "kWh"

    class UnitOfPower(StrEnum):
        WATT = "W"

    class UnitOfElectricPotential(StrEnum):
        VOLT = "V"

    class UnitOfTime(StrEnum):
        SECONDS = "s"
        MINUTES = "min"

    const.Platform = Platform
    const.EntityCategory = EntityCategory
    const.CONF_EMAIL = "email"
    const.CONF_PASSWORD = "password"
    const.PERCENTAGE = "%"
    const.SIGNAL_STRENGTH_DECIBELS_MILLIWATT = "dBm"
    const.UnitOfTemperature = UnitOfTemperature
    const.UnitOfVolume = UnitOfVolume
    const.UnitOfVolumeFlowRate = UnitOfVolumeFlowRate
    const.UnitOfEnergy = UnitOfEnergy
    const.UnitOfPower = UnitOfPower
    const.UnitOfElectricPotential = UnitOfElectricPotential
    const.UnitOfTime = UnitOfTime

    # homeassistant.core
    core = _make_module("homeassistant.core")
    core.CALLBACK_TYPE = Any
    core.HomeAssistant = Any
    core.ServiceCall = Any
    core.callback = lambda fn: fn

    # homeassistant.exceptions
    exc = _make_module("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        def __init__(
            self,
            *args: Any,
            translation_domain: str | None = None,
            translation_key: str | None = None,
            translation_placeholders: dict[str, Any] | None = None,
        ) -> None:
            super().__init__(*args or (translation_key or "",))
            self.translation_domain = translation_domain
            self.translation_key = translation_key
            self.translation_placeholders = translation_placeholders or {}

    class ServiceValidationError(HomeAssistantError):
        pass

    class ConfigEntryAuthFailed(HomeAssistantError):
        pass

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    exc.HomeAssistantError = HomeAssistantError
    exc.ServiceValidationError = ServiceValidationError
    exc.ConfigEntryAuthFailed = ConfigEntryAuthFailed
    exc.ConfigEntryNotReady = ConfigEntryNotReady

    # homeassistant.config_entries
    ce = _make_module("homeassistant.config_entries")

    class ConfigEntryState(StrEnum):
        LOADED = "loaded"
        NOT_LOADED = "not_loaded"

    class ConfigEntry:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

        def __init__(self) -> None:
            self.hass: Any = None
            self._unique_id: str | None = None
            self._reauth_entry: Any = None
            self._reconfigure_entry: Any = None

        async def async_set_unique_id(self, unique_id: str) -> None:
            self._unique_id = unique_id

        def _abort_if_unique_id_configured(self) -> None:
            pass

        def _abort_if_unique_id_mismatch(self) -> None:
            pass

        def _get_reauth_entry(self) -> Any:
            return self._reauth_entry

        def _get_reconfigure_entry(self) -> Any:
            return self._reconfigure_entry

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

        def async_update_reload_and_abort(self, entry: Any, **kwargs: Any) -> dict[str, Any]:
            return {"type": "abort", "entry": entry, **kwargs}

    class OptionsFlow:
        def __init__(self) -> None:
            self.hass: Any = None
            self.config_entry: Any = None

        def async_show_form(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "form", **kwargs}

        def async_create_entry(self, **kwargs: Any) -> dict[str, Any]:
            return {"type": "create_entry", **kwargs}

    ce.ConfigEntry = ConfigEntry
    ce.ConfigEntryState = ConfigEntryState
    ce.ConfigFlow = ConfigFlow
    ce.ConfigFlowResult = dict[str, Any]
    ce.OptionsFlow = OptionsFlow

    # homeassistant.util / dt / unit_conversion
    util = _make_module("homeassistant.util")
    dt = _make_module("homeassistant.util.dt")
    dt.now = lambda: datetime.now(UTC)
    dt.utcnow = lambda: datetime.now(UTC)
    util.dt = dt

    uc = _make_module("homeassistant.util.unit_conversion")

    class EnergyConverter:
        UNIT_CLASS = "energy"

    class VolumeConverter:
        UNIT_CLASS = "volume"

    uc.EnergyConverter = EnergyConverter
    uc.VolumeConverter = VolumeConverter

    # homeassistant.helpers.*
    _make_module("homeassistant.helpers")

    cv = _make_module("homeassistant.helpers.config_validation")
    cv.string = str
    cv.config_entry_only_config_schema = lambda domain: lambda config: config

    typing_mod = _make_module("homeassistant.helpers.typing")
    typing_mod.ConfigType = dict[str, Any]

    aio_mod = _make_module("homeassistant.helpers.aiohttp_client")
    aio_mod.async_get_clientsession = MagicMock()

    ep = _make_module("homeassistant.helpers.entity_platform")
    ep.AddEntitiesCallback = Any

    sel = _make_module("homeassistant.helpers.selector")

    class TextSelectorType(StrEnum):
        EMAIL = "email"
        PASSWORD = "password"
        TEXT = "text"

    @dataclass
    class TextSelectorConfig:
        type: TextSelectorType = TextSelectorType.TEXT

    class TextSelector:
        def __init__(self, config: TextSelectorConfig) -> None:
            self.config = config

        def __call__(self, value: Any) -> str:
            return str(value)

    sel.TextSelectorType = TextSelectorType
    sel.TextSelectorConfig = TextSelectorConfig
    sel.TextSelector = TextSelector

    dr = _make_module("homeassistant.helpers.device_registry")
    dr.CONNECTION_NETWORK_MAC = "mac"

    def format_mac(mac: str) -> str:
        clean = mac.replace(":", "").replace("-", "").lower()
        if len(clean) == 12:
            return ":".join(clean[i : i + 2] for i in range(0, 12, 2))
        return mac.lower()

    dr.format_mac = format_mac

    class DeviceInfo(dict):
        pass

    class DeviceEntry:
        def __init__(self, identifiers: set[tuple[str, str]] | None = None) -> None:
            self.identifiers = identifiers or set()

    dr.DeviceInfo = DeviceInfo
    dr.DeviceEntry = DeviceEntry
    dr.async_get = MagicMock()

    ev = _make_module("homeassistant.helpers.event")
    ev.async_call_later = MagicMock(return_value=MagicMock())
    ev.async_track_time_interval = MagicMock(return_value=MagicMock())
    ev.async_track_time_change = MagicMock(return_value=MagicMock())

    storage = _make_module("homeassistant.helpers.storage")

    class Store:
        def __init__(self, hass: Any, version: int, key: str) -> None:
            self.hass = hass
            self.version = version
            self.key = key
            self.saved_data: Any = None
            self.delay_save_calls: list[Any] = []
            self.save_calls: list[Any] = []

        async def async_load(self) -> Any:
            return self.saved_data

        async def async_save(self, data: Any) -> None:
            self.saved_data = data
            self.save_calls.append(data)

        def async_delay_save(self, data_func: Any, delay: float) -> None:
            self.delay_save_calls.append((data_func, delay))

    storage.Store = Store

    uc_mod = _make_module("homeassistant.helpers.update_coordinator")

    class UpdateFailed(Exception):
        pass

    class DataUpdateCoordinator:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            config_entry: Any = None,
            name: str = "",
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.config_entry = config_entry
            self.name = name
            self.update_interval = update_interval
            self.last_update_success = True
            self.data: Any = None
            self.listener_updates = 0

        def async_update_listeners(self) -> None:
            self.listener_updates += 1

        async def async_request_refresh(self) -> None:
            self.data = await self._async_update_data()

        async def async_config_entry_first_refresh(self) -> None:
            self.data = await self._async_update_data()

        async def async_shutdown(self) -> None:
            pass

    class CoordinatorEntity:
        def __class_getitem__(cls, _item: Any) -> type:
            return cls

        def __init__(self, coordinator: Any) -> None:
            self.coordinator = coordinator
            self.hass = coordinator.hass

        @property
        def available(self) -> bool:
            return bool(self.coordinator.last_update_success)

    uc_mod.UpdateFailed = UpdateFailed
    uc_mod.DataUpdateCoordinator = DataUpdateCoordinator
    uc_mod.CoordinatorEntity = CoordinatorEntity

    # homeassistant.components.*
    comp = _make_module("homeassistant.components")

    pn = _make_module("homeassistant.components.persistent_notification")
    pn.async_create = MagicMock()
    comp.persistent_notification = pn

    diag = _make_module("homeassistant.components.diagnostics")
    diag.REDACTED = "**REDACTED**"

    def async_redact_data(data: Any, to_redact: set[str]) -> Any:
        if isinstance(data, dict):
            return {
                k: diag.REDACTED if k in to_redact else async_redact_data(v, to_redact)
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [async_redact_data(item, to_redact) for item in data]
        return data

    diag.async_redact_data = async_redact_data
    comp.diagnostics = diag

    _make_module("homeassistant.components.recorder")
    rec_models = _make_module("homeassistant.components.recorder.models")

    class StatisticMeanType(StrEnum):
        NONE = "none"

    @dataclass
    class StatisticData:
        start: datetime
        state: float | None = None
        sum: float | None = None

    @dataclass
    class StatisticMetaData:
        mean_type: Any
        has_sum: bool
        name: str
        source: str
        statistic_id: str
        unit_class: str | None
        unit_of_measurement: str | None

    rec_models.StatisticMeanType = StatisticMeanType
    rec_models.StatisticData = StatisticData
    rec_models.StatisticMetaData = StatisticMetaData

    rec_stats = _make_module("homeassistant.components.recorder.statistics")
    rec_stats.async_add_external_statistics = MagicMock()

    # Platforms
    bs = _make_module("homeassistant.components.binary_sensor")

    class BinarySensorDeviceClass(StrEnum):
        RUNNING = "running"
        CONNECTIVITY = "connectivity"

    class BinarySensorEntity:
        pass

    bs.BinarySensorDeviceClass = BinarySensorDeviceClass
    bs.BinarySensorEntity = BinarySensorEntity

    btn = _make_module("homeassistant.components.button")

    class ButtonEntity:
        pass

    btn.ButtonEntity = ButtonEntity

    lt = _make_module("homeassistant.components.light")

    class ColorMode(StrEnum):
        RGB = "rgb"

    class LightEntity:
        pass

    lt.ATTR_RGB_COLOR = "rgb_color"
    lt.ColorMode = ColorMode
    lt.LightEntity = LightEntity

    num = _make_module("homeassistant.components.number")

    class NumberDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        DURATION = "duration"

    class NumberMode(StrEnum):
        BOX = "box"

    @dataclass(frozen=True, kw_only=True)
    class NumberEntityDescription:
        key: str
        device_class: Any = None
        native_unit_of_measurement: Any = None
        native_min_value: float | None = None
        native_max_value: float | None = None
        native_step: float | None = None
        mode: Any = None
        entity_category: Any = None

    class NumberEntity:
        pass

    num.NumberDeviceClass = NumberDeviceClass
    num.NumberMode = NumberMode
    num.NumberEntityDescription = NumberEntityDescription
    num.NumberEntity = NumberEntity

    sel_comp = _make_module("homeassistant.components.select")

    @dataclass(frozen=True, kw_only=True)
    class SelectEntityDescription:
        key: str
        entity_category: Any = None

    class SelectEntity:
        pass

    sel_comp.SelectEntityDescription = SelectEntityDescription
    sel_comp.SelectEntity = SelectEntity

    sen = _make_module("homeassistant.components.sensor")

    class SensorDeviceClass(StrEnum):
        TEMPERATURE = "temperature"
        WATER = "water"
        ENERGY = "energy"
        MONETARY = "monetary"
        DURATION = "duration"
        VOLUME_FLOW_RATE = "volume_flow_rate"
        POWER = "power"
        VOLTAGE = "voltage"
        SIGNAL_STRENGTH = "signal_strength"
        TIMESTAMP = "timestamp"

    class SensorStateClass(StrEnum):
        MEASUREMENT = "measurement"
        TOTAL = "total"
        TOTAL_INCREASING = "total_increasing"

    @dataclass(frozen=True, kw_only=True)
    class SensorEntityDescription:
        key: str
        device_class: Any = None
        native_unit_of_measurement: Any = None
        suggested_unit_of_measurement: Any = None
        state_class: Any = None
        suggested_display_precision: int | None = None
        entity_category: Any = None
        entity_registry_enabled_default: bool = True

    class SensorEntity:
        pass

    sen.SensorDeviceClass = SensorDeviceClass
    sen.SensorStateClass = SensorStateClass
    sen.SensorEntityDescription = SensorEntityDescription
    sen.SensorEntity = SensorEntity


_install_ha_stubs()

import pytest  # noqa: E402


@pytest.fixture
def fake_hass() -> MagicMock:
    """Return a minimal mock HomeAssistant instance."""
    hass = MagicMock()
    hass.config.currency = "BRL"
    hass.bus = MagicMock()
    hass.bus.async_fire = MagicMock()
    hass.loop = MagicMock()
    hass.loop.call_soon_threadsafe = lambda fn, *args: fn(*args)

    async def _run_in_executor(fn: Any, *args: Any) -> Any:
        return fn(*args)

    hass.async_add_executor_job = AsyncMock(side_effect=_run_in_executor)
    hass.async_create_task = MagicMock(side_effect=lambda coro: coro.close())
    return hass
