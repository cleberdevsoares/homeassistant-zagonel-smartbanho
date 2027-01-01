"""LED fixed-color light for Zagonel Smart Banho."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ATTR_RGB_COLOR, ColorMode, LightEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ZagonelConfigEntry
from .coordinator import Shower, ZagonelCoordinator
from .entity import ZagonelEntity

POWER_LED_MODE = 0
FIXED_COLOR_MODE = 2


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ZagonelConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Zagonel LED light entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        ZagonelLed(coordinator, shower, "led")
        for shower in coordinator.showers.values()
    )


class ZagonelLed(ZagonelEntity, LightEntity):
    """Fixed-color LED configuration control.

    Placed in EntityCategory.CONFIG so it does not pollute room light counts.
    Turning on activates fixed-color mode (and optionally sets the RGB color);
    turning off returns the LED to the previous dynamic mode (default: by power).
    Changes made while the shower is running are queued and sent automatically
    as soon as the shower stops.
    """

    _attr_color_mode = ColorMode.RGB
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, coordinator: ZagonelCoordinator, shower: Shower, key: str
    ) -> None:
        super().__init__(coordinator, shower, key)
        self._previous_dynamic_mode = POWER_LED_MODE

    def _effective(self, key: str) -> Any:
        """Return a pending queued value if present, otherwise the last reported char."""
        if key in self.shower.pending_commands:
            return self.shower.pending_commands[key]
        return self.shower.chars.get(key)

    def _track_dynamic_mode(self) -> None:
        mode = self._effective("Rgb_Mode")
        if isinstance(mode, int) and mode != FIXED_COLOR_MODE:
            self._previous_dynamic_mode = mode

    @property
    def available(self) -> bool:
        """Stay available even while running so LED changes can be queued."""
        return (
            super().available
            and self.coordinator.mqtt is not None
            and self.coordinator.mqtt_connected
            and bool(self.shower.chars)
        )

    @property
    def is_on(self) -> bool:
        """Return True when the LED is in fixed-color mode."""
        self._track_dynamic_mode()
        return self._effective("Rgb_Mode") == FIXED_COLOR_MODE

    @property
    def brightness(self) -> int | None:
        """Return full brightness when on since ColorMode.RGB requires non-null brightness."""
        return 255 if self.is_on else None

    @property
    def rgb_color(self) -> tuple[int, int, int] | None:
        """Return the configured RGB color tuple."""
        color = str(self._effective("Rgb_Color") or "").lstrip("#")
        if len(color) != 6:
            return None
        try:
            return (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))
        except ValueError:
            return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate fixed-color mode and apply the requested RGB color if provided."""
        self._track_dynamic_mode()
        rgb = kwargs.get(ATTR_RGB_COLOR)
        if rgb is not None:
            await self.coordinator.async_send(
                self.shower,
                "Rgb_Color",
                "#{:02X}{:02X}{:02X}".format(*rgb),
                queue_if_running=True,
            )
        if self._effective("Rgb_Mode") != FIXED_COLOR_MODE:
            await self.coordinator.async_send(
                self.shower,
                "Rgb_Mode",
                FIXED_COLOR_MODE,
                queue_if_running=True,
            )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Return the LED from fixed-color mode to the previous dynamic mode."""
        if self._effective("Rgb_Mode") == FIXED_COLOR_MODE:
            await self.coordinator.async_send(
                self.shower,
                "Rgb_Mode",
                self._previous_dynamic_mode,
                queue_if_running=True,
            )
