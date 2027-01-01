"""Diagnostics support for Zagonel Smart Banho."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from . import ZagonelConfigEntry
from .const import (
    CONF_DB_HOST,
    CONF_DB_PASSWORD,
    CONF_DB_USER,
    CONF_RESIDENTS,
    DOMAIN,
)
from .coordinator import Shower, ZagonelCoordinator

TO_REDACT: set[str] = {
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_DB_HOST,
    CONF_DB_USER,
    CONF_DB_PASSWORD,
    CONF_RESIDENTS,
    "token",
    "user_id",
    "userId",
    "User_Id",
    "userName",
    "mac",
    "MAC",
    "mac_addresses",
    "Hw_Id",
    "Wifi_SSID",
}


def _shower_diagnostics(
    coordinator: ZagonelCoordinator, shower: Shower
) -> dict[str, Any]:
    """Build a JSON-serializable diagnostic snapshot for a single shower."""
    return {
        "device_id": shower.device_id,
        "name": shower.name,
        "running": shower.running,
        "awaiting_measure": shower.awaiting_measure,
        "last_status": shower.last_status.isoformat() if shower.last_status else None,
        "session_start": (
            shower.session_start.isoformat() if shower.session_start else None
        ),
        "pending_commands": dict(shower.pending_commands),
        "pending_fetch_timers": len(
            coordinator._fetch_timers.get(shower.device_id, [])
        ),
        "has_pending_resident": shower.pending_resident is not None,
        "has_last_resident": shower.last_resident is not None,
        "chars": dict(shower.chars),
        "status": dict(shower.status),
        "last_measure": (
            shower.last_measure.as_event_data() if shower.last_measure else None
        ),
        "today": asdict(shower.today),
        "month": asdict(shower.month),
    }


def _coordinator_summary(coordinator: ZagonelCoordinator) -> dict[str, Any]:
    """Build a high-level runtime summary for the coordinator."""
    return {
        "mqtt_connected": coordinator.mqtt_connected,
        "last_update_success": coordinator.last_update_success,
        "importing": coordinator.importing,
        "db_configured": coordinator.db is not None,
        "db_ok": coordinator.db_ok,
        "db_queue_length": len(coordinator._queue),
        "power_220v": coordinator.power_220v,
        "power_127v": coordinator.power_127v,
        "residents_count": len(coordinator.residents),
        "energy_price": coordinator.api.energy_price,
        "water_price": coordinator.api.water_price,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ZagonelConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry with all credentials redacted."""
    coordinator = entry.runtime_data
    payload = {
        "entry": {
            "entry_id": entry.entry_id,
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
        "coordinator": _coordinator_summary(coordinator),
        "showers": {
            device_id: _shower_diagnostics(coordinator, shower)
            for device_id, shower in coordinator.showers.items()
        },
    }
    return async_redact_data(payload, TO_REDACT)


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ZagonelConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for a single shower device with all credentials redacted."""
    coordinator = entry.runtime_data
    device_id = next(
        (ident for domain, ident in device.identifiers if domain == DOMAIN),
        None,
    )
    shower = coordinator.showers.get(device_id) if device_id else None
    payload = {
        "coordinator": _coordinator_summary(coordinator),
        "shower": (
            _shower_diagnostics(coordinator, shower) if shower is not None else None
        ),
    }
    return async_redact_data(payload, TO_REDACT)
