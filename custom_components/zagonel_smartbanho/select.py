"""Select entities (control, LED, parental modes, and shower resident) for Zagonel Smart Banho."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ZagonelConfigEntry
from .const import CONTROL_MODES, DOMAIN, PARENTAL_MODES, RGB_MODES, UNIDENTIFIED
from .coordinator import Shower, ZagonelCoordinator
from .entity import ZagonelControlEntity, ZagonelEntity


@dataclass(frozen=True, kw_only=True)
class ZagonelSelectDescription(SelectEntityDescription):
    """Describes a Zagonel mode selector entity."""

    field: str
    values: dict[int, str]


SELECTS: tuple[ZagonelSelectDescription, ...] = (
    ZagonelSelectDescription(
        key="control_mode", field="Control_Mode", values=CONTROL_MODES
    ),
    ZagonelSelectDescription(
        key="led_mode",
        field="Rgb_Mode",
        values=RGB_MODES,
        entity_category=EntityCategory.CONFIG,
    ),
    ZagonelSelectDescription(
        key="parental_mode",
        field="Parental_Mode",
        values=PARENTAL_MODES,
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ZagonelConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Zagonel select entities."""
    coordinator = entry.runtime_data
    entities: list[SelectEntity] = [
        ZagonelSelect(coordinator, shower, description)
        for shower in coordinator.showers.values()
        for description in SELECTS
    ]
    if coordinator.residents:
        entities.extend(
            ZagonelResidentSelect(coordinator, shower)
            for shower in coordinator.showers.values()
        )
    async_add_entities(entities)


class ZagonelSelect(ZagonelControlEntity, SelectEntity):
    """Writable mode selector for a Zagonel shower."""

    entity_description: ZagonelSelectDescription

    def __init__(
        self,
        coordinator: ZagonelCoordinator,
        shower: Shower,
        description: ZagonelSelectDescription,
    ) -> None:
        super().__init__(coordinator, shower, description.key)
        self.entity_description = description
        self._attr_options = list(description.values.values())

    @property
    def current_option(self) -> str | None:
        """Return the currently active option."""
        return self.entity_description.values.get(
            self.shower.chars.get(self.entity_description.field)
        )

    async def async_select_option(self, option: str) -> None:
        """Validate and send the selected mode to the shower."""
        value = next(
            (k for k, v in self.entity_description.values.items() if v == option),
            None,
        )
        if value is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_option",
                translation_placeholders={"option": option},
            )
        await self.coordinator.async_send(
            self.shower, self.entity_description.field, value
        )


class ZagonelResidentSelect(ZagonelEntity, SelectEntity):
    """Selector to indicate or update the resident taking a shower.

    Inherits from ZagonelEntity (not ZagonelControlEntity) so it remains usable
    while the shower is running.
    """

    def __init__(self, coordinator: ZagonelCoordinator, shower: Shower) -> None:
        super().__init__(coordinator, shower, "resident")
        self._attr_options = [*coordinator.residents, UNIDENTIFIED]

    @property
    def current_option(self) -> str | None:
        """Return the active pending resident during a shower, or the last shower's resident."""
        if (
            self.shower.running
            or self.shower.awaiting_measure
            or self.shower.pending_resident is not None
        ):
            return self.shower.pending_resident or UNIDENTIFIED
        if self.shower.last_resident is not None:
            return self.shower.last_resident
        return UNIDENTIFIED if self.shower.last_measure is not None else None

    async def async_select_option(self, option: str) -> None:
        """Assign the selected resident to the current or most recent shower."""
        if option not in self._attr_options:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_option",
                translation_placeholders={"option": option},
            )
        await self.coordinator.async_set_resident(self.shower.device_id, option, None)
