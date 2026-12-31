"""Base entity classes for Zagonel Smart Banho."""

from __future__ import annotations

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import Shower, ZagonelCoordinator


class ZagonelEntity(CoordinatorEntity[ZagonelCoordinator]):
    """Base entity bound to a single shower."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: ZagonelCoordinator, shower: Shower, key: str
    ) -> None:
        super().__init__(coordinator)
        self.shower = shower
        self._attr_unique_id = f"{shower.device_id}_{key}"
        self._attr_translation_key = key

        connections: set[tuple[str, str]] = {
            (dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac))
            for mac in shower.mac_addresses
        }

        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, shower.device_id)},
            connections=connections,
            name=shower.name,
            manufacturer=MANUFACTURER,
            model=MODEL,
            sw_version=shower.chars.get("Fw_Version"),
            hw_version=shower.chars.get("Hw_Version"),
        )


class ZagonelControlEntity(ZagonelEntity):
    """Writable entity; the shower hardware only accepts changes while idle."""

    @property
    def available(self) -> bool:
        """Return True when the coordinator is healthy, MQTT is up, and the shower is off."""
        return (
            super().available
            and self.coordinator.can_send(self.shower)
            and bool(self.shower.chars)
        )
