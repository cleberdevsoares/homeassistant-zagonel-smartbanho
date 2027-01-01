"""Binary sensors for Zagonel Smart Banho."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ZagonelConfigEntry
from .entity import ZagonelEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ZagonelConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Zagonel binary sensor entities."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = []
    for shower in coordinator.showers.values():
        entities.append(ZagonelRunning(coordinator, shower, "running"))
        entities.append(ZagonelConnected(coordinator, shower, "connected"))
    async_add_entities(entities)


class ZagonelRunning(ZagonelEntity, BinarySensorEntity):
    """Indicates whether water is currently flowing through the shower."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool:
        """Return True while the shower is running."""
        return self.shower.running

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the timestamp of the last live status packet."""
        return {
            "ultimo_status": (
                self.shower.last_status.isoformat()
                if self.shower.last_status
                else None
            )
        }


class ZagonelConnected(ZagonelEntity, BinarySensorEntity):
    """Indicates whether the cloud MQTT connection is active."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Reflect MQTT connectivity even if a REST history poll fails."""
        return self.coordinator.mqtt is not None

    @property
    def is_on(self) -> bool:
        """Return True while connected to the Zagonel MQTT broker."""
        return self.coordinator.mqtt_connected
