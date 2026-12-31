"""Unit tests for integration setup and domain services."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.zagonel_smartbanho import async_setup
from custom_components.zagonel_smartbanho.const import (
    DOMAIN,
    SERVICE_IMPORT_HISTORY,
    SERVICE_SET_RESIDENT,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError


async def test_services_validation_and_multi_entry_banho_id(
    fake_hass: MagicMock,
) -> None:
    registered: dict[str, object] = {}

    def _register(domain: str, service: str, handler: object, schema: object = None) -> None:
        assert domain == DOMAIN
        registered[service] = handler

    fake_hass.services.async_register = _register
    assert await async_setup(fake_hass, {}) is True
    assert SERVICE_SET_RESIDENT in registered
    assert SERVICE_IMPORT_HISTORY in registered

    set_resident = registered[SERVICE_SET_RESIDENT]
    import_history = registered[SERVICE_IMPORT_HISTORY]

    # Reject empty call
    with pytest.raises(ServiceValidationError) as err:
        await set_resident(SimpleNamespace(data={}))  # type: ignore[operator]
    assert err.value.translation_key == "resident_or_mood_required"

    # Reject when no entry is loaded
    fake_hass.config_entries.async_entries.return_value = []
    with pytest.raises(ServiceValidationError) as err2:
        await set_resident(SimpleNamespace(data={"morador": "Alice"}))  # type: ignore[operator]
    assert err2.value.translation_key == "integration_not_loaded"

    # Multi-entry banho_id checks DB-configured entries until one updates a row
    coord_no_db = SimpleNamespace(db=None, async_set_resident_for=AsyncMock(return_value=0))
    coord_db_miss = SimpleNamespace(db=object(), async_set_resident_for=AsyncMock(return_value=0))
    coord_db_hit = SimpleNamespace(db=object(), async_set_resident_for=AsyncMock(return_value=1))
    fake_hass.config_entries.async_entries.return_value = [
        SimpleNamespace(state=ConfigEntryState.LOADED, runtime_data=coord_no_db),
        SimpleNamespace(state=ConfigEntryState.LOADED, runtime_data=coord_db_miss),
        SimpleNamespace(state=ConfigEntryState.LOADED, runtime_data=coord_db_hit),
    ]

    await set_resident(SimpleNamespace(data={"morador": "Alice", "banho_id": "m99"}))  # type: ignore[operator]
    coord_no_db.async_set_resident_for.assert_not_awaited()
    coord_db_miss.async_set_resident_for.assert_awaited_once_with("m99", "Alice", None)
    coord_db_hit.async_set_resident_for.assert_awaited_once_with("m99", "Alice", None)

    # Import history triggers on every loaded entry
    c1 = SimpleNamespace(start_history_import=MagicMock())
    c2 = SimpleNamespace(start_history_import=MagicMock())
    fake_hass.config_entries.async_entries.return_value = [
        SimpleNamespace(state=ConfigEntryState.LOADED, runtime_data=c1),
        SimpleNamespace(state=ConfigEntryState.LOADED, runtime_data=c2),
    ]
    await import_history(SimpleNamespace(data={}))  # type: ignore[operator]
    c1.start_history_import.assert_called_once()
    c2.start_history_import.assert_called_once()
