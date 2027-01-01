"""State coordinator for Zagonel Smart Banho."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pymysql

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Measure,
    ZagonelApi,
    ZagonelAuthError,
    ZagonelError,
    raw_power_to_watts,
)
from .const import (
    CONF_DB_HOST,
    CONF_DB_NAME,
    CONF_DB_PASSWORD,
    CONF_DB_PORT,
    CONF_DB_USER,
    CONF_POWER_127V,
    CONF_POWER_220V,
    CONF_RESIDENTS,
    DEFAULT_DB_PORT,
    DOMAIN,
    EVENT_SHOWER_FINISHED,
    EVENT_SHOWER_STARTED,
    IMPORT_BATCH,
    IMPORT_DELAY,
    LIVE_POLL_SECONDS,
    LOGGER,
    MEASURE_FETCH_DELAYS,
    PENDING_RESIDENT_TTL_SECONDS,
    POLL_INTERVAL_MINUTES,
    POWER_FACTOR_127V,
    POWER_FACTOR_220V,
    REFRESH_AFTER_COMMAND_DELAY,
    RUNNING_TIMEOUT,
    UNIDENTIFIED,
    VISITOR,
)
from .db import BanhoDB, measure_row
from .mqtt import ZagonelMqtt
from .statistics import BanhoStatistics

STORAGE_VERSION = 1


@dataclass
class Totals:
    """Aggregated shower metrics over a time window."""

    count: int = 0
    water_l: float = 0.0
    energy_kwh: float = 0.0
    cost: float = 0.0
    duration_s: int = 0

    @classmethod
    def from_measures(cls, measures: list[Measure]) -> Totals:
        """Compute totals from a list of finished shower measures."""
        return cls(
            count=len(measures),
            water_l=sum(m.water_l for m in measures),
            energy_kwh=sum(m.energy_kwh for m in measures),
            cost=sum(m.cost for m in measures),
            duration_s=sum(m.duration_s for m in measures),
        )


@dataclass
class Shower:
    """Runtime state of a single Zagonel shower."""

    device_id: str
    name: str
    mac: str | None = None
    power_220v: float = POWER_FACTOR_220V
    power_127v: float = POWER_FACTOR_127V
    chars: dict[str, Any] = field(default_factory=dict)
    status: dict[str, Any] = field(default_factory=dict)
    running: bool = False
    last_status: datetime | None = None
    last_measure: Measure | None = None
    today: Totals = field(default_factory=Totals)
    month: Totals = field(default_factory=Totals)
    day_start: datetime | None = None
    month_start: datetime | None = None
    session_start: datetime | None = None
    awaiting_measure: bool = False
    pending_resident: str | None = None
    pending_mood: str | None = None
    pending_set_at: datetime | None = None
    last_resident: str | None = None
    last_mood: str | None = None
    residents_month: dict[str, dict[str, float]] = field(default_factory=dict)
    pending_commands: dict[str, Any] = field(default_factory=dict)

    @property
    def mac_addresses(self) -> list[str]:
        """Return all known MAC addresses (cloud BLE MAC and MQTT Wi-Fi Hw_Id)."""
        macs: list[str] = []
        for raw_mac in (self.mac, self.chars.get("Hw_Id")):
            if not raw_mac:
                continue
            cleaned = str(raw_mac).strip()
            if len(cleaned) == 12 and ":" not in cleaned and "-" not in cleaned:
                cleaned = ":".join(cleaned[i : i + 2] for i in range(0, 12, 2))
            if cleaned not in macs:
                macs.append(cleaned)
        return macs

    def live(self, key: str, scale: float = 1000) -> float | None:
        """Read and scale a live status telemetry field."""
        value = self.status.get(key)
        return None if value is None else value / scale

    @property
    def live_power_w(self) -> float | None:
        """Return current instantaneous power in watts (0 while idle)."""
        if not self.running:
            return 0.0
        if self.status.get("Pw") is None:
            return None
        return raw_power_to_watts(
            self.status["Pw"],
            self.status.get("Vi") or 0,
            self.power_220v,
            self.power_127v,
        )


def parse_residents(raw: str | None) -> list[str]:
    """Parse a comma-separated resident list and append Visitor automatically."""
    names = [n.strip() for n in (raw or "").split(",") if n.strip()]
    if names and not any(n.casefold() == VISITOR.casefold() for n in names):
        names.append(VISITOR)
    return names


class ZagonelCoordinator(DataUpdateCoordinator[dict[str, Shower]]):
    """Merge REST polling (history), MQTT push (live state), and optional resident DB."""

    config_entry: ConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: ZagonelApi
    ) -> None:
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=POLL_INTERVAL_MINUTES),
        )
        self.api = api
        self.mqtt: ZagonelMqtt | None = None
        self.mqtt_connected = False
        self.showers: dict[str, Shower] = {}
        self.residents = parse_residents(entry.options.get(CONF_RESIDENTS))
        self.power_220v = float(
            entry.options.get(CONF_POWER_220V) or POWER_FACTOR_220V
        )
        self.power_127v = float(
            entry.options.get(CONF_POWER_127V) or POWER_FACTOR_127V
        )
        self.db: BanhoDB | None = None
        self.db_ok = False
        self._queue: list[dict[str, Any]] = []
        self._queue_dirty = False
        self._store: Store = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}_{entry.entry_id}_fila"
        )
        self._off_timers: dict[str, CALLBACK_TYPE] = {}
        self._fetch_timers: dict[str, list[CALLBACK_TYPE]] = {}
        self._pending_flush_timers: dict[str, CALLBACK_TYPE] = {}
        self._command_refresh_timer: CALLBACK_TYPE | None = None
        self._live_poll: CALLBACK_TYPE | None = None
        self._live_poll_count = 0
        self._midnight_reset: CALLBACK_TYPE | None = None
        self.importing = False
        self.stats = BanhoStatistics(hass, entry.entry_id)

    async def async_setup(self) -> None:
        """Authenticate, discover showers, prepare MQTT client and optional database."""
        await self.stats.async_load()
        try:
            await self.api.login()
            raw_showers = await self.api.get_showers()
        except ZagonelAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ZagonelError as err:
            raise ConfigEntryNotReady(str(err)) from err
        for raw in raw_showers:
            device_id = raw.get("_id") or raw.get("id")
            if not device_id:
                continue
            self.showers[device_id] = Shower(
                device_id=device_id,
                name=raw.get("showerName") or "Shower",
                mac=raw.get("MAC"),
                power_220v=self.power_220v,
                power_127v=self.power_127v,
            )
        self.mqtt = ZagonelMqtt(
            self.hass,
            self.api.user_id or "",
            list(self.showers),
            self._handle_mqtt_message,
            self._handle_mqtt_connection,
            client_id_suffix=self.config_entry.entry_id[:12],
        )
        options = self.config_entry.options
        if options.get(CONF_DB_HOST):
            self.db = BanhoDB(
                options[CONF_DB_HOST],
                int(options.get(CONF_DB_PORT) or DEFAULT_DB_PORT),
                options.get(CONF_DB_NAME, ""),
                options.get(CONF_DB_USER, ""),
                options.get(CONF_DB_PASSWORD, ""),
            )
            self._queue = (await self._store.async_load()) or []
            try:
                await self.hass.async_add_executor_job(self.db.setup)
                self.db_ok = True
            except pymysql.Error as err:
                LOGGER.warning(
                    "Shower database unavailable (%s); new showers will be queued locally",
                    err,
                )

    async def async_start_push(self) -> None:
        """Start MQTT push, periodic getChars polling, and midnight daily reset."""
        if self.mqtt is not None:
            await self.mqtt.async_start()
            self._live_poll = async_track_time_interval(
                self.hass,
                self._poll_live_status,
                timedelta(seconds=LIVE_POLL_SECONDS),
            )
        self._midnight_reset = async_track_time_change(
            self.hass, self._handle_midnight, hour=0, minute=0, second=1
        )

    @callback
    def _poll_live_status(self, _now: datetime) -> None:
        if self.mqtt is not None and self.mqtt_connected:
            self.mqtt.request_status()
            self._live_poll_count += 1
            if self._live_poll_count % 4 == 0 and not any(
                s.running for s in self.showers.values()
            ):
                self.mqtt.request_chars()

    @callback
    def _handle_midnight(self, now: datetime) -> None:
        """Reset daily totals promptly at midnight without waiting for the next poll."""
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for shower in self.showers.values():
            shower.today = Totals()
            shower.day_start = day_start
        self.async_update_listeners()

    async def async_shutdown(self) -> None:
        """Cancel timers, stop MQTT, and flush persisted storage cleanly."""
        if self._live_poll is not None:
            self._live_poll()
            self._live_poll = None
        if self._midnight_reset is not None:
            self._midnight_reset()
            self._midnight_reset = None
        if self._command_refresh_timer is not None:
            self._command_refresh_timer()
            self._command_refresh_timer = None
        for cancel in self._off_timers.values():
            cancel()
        self._off_timers.clear()
        for cancel in self._pending_flush_timers.values():
            cancel()
        self._pending_flush_timers.clear()
        for timers in self._fetch_timers.values():
            for cancel in timers:
                cancel()
        self._fetch_timers.clear()
        if self.mqtt is not None:
            await self.mqtt.async_stop()
        if self.db is not None and self._queue_dirty:
            await self._store.async_save(self._queue)
            self._queue_dirty = False
        await self.stats.async_flush()
        await super().async_shutdown()

    async def _async_update_data(self) -> dict[str, Shower]:
        """Fetch recent cloud measures, update totals, statistics, DB, and fire events."""
        now = dt_util.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        try:
            for shower in self.showers.values():
                previous = shower.last_measure
                # Look slightly before month_start across a month boundary so a shower
                # started just before midnight on the last day of the month is never missed.
                fetch_since = month_start
                if previous is not None and previous.start < month_start:
                    fetch_since = max(
                        previous.start, month_start - timedelta(hours=2)
                    )
                elif now.day == 1 and now.hour < 2:
                    fetch_since = month_start - timedelta(hours=2)

                measures = await self.api.get_measures_since(
                    shower.device_id, fetch_since
                )
                if len(measures) >= 250:
                    LOGGER.warning(
                        "More than 250 showers returned for %s; monthly total may be truncated",
                        shower.name,
                    )

                month_measures = [m for m in measures if m.start >= month_start]
                newest = max(measures, key=lambda m: m.start, default=None)
                if newest is not None:
                    shower.last_measure = newest
                elif previous is None:
                    recent = await self.api.get_measures_since(
                        shower.device_id, month_start - timedelta(days=62)
                    )
                    shower.last_measure = max(
                        recent, key=lambda m: m.start, default=None
                    )

                shower.month = Totals.from_measures(month_measures)
                shower.today = Totals.from_measures(
                    [m for m in month_measures if m.start >= day_start]
                )
                shower.day_start = day_start
                shower.month_start = month_start

                new_measures = (
                    sorted(
                        (
                            m
                            for m in measures
                            if m.id != previous.id and m.start > previous.start
                        ),
                        key=lambda m: m.start,
                    )
                    if previous is not None
                    else []
                )
                claimed_events: list[tuple[Measure, str, str | None]] = []
                if new_measures:
                    for cancel in self._fetch_timers.pop(shower.device_id, []):
                        cancel()
                for measure in new_measures:
                    self._claim_measure(shower, measure)
                    claimed_events.append(
                        (measure, shower.last_resident or UNIDENTIFIED, shower.last_mood)
                    )

                self._update_statistics(shower, measures)
                if self.db is not None:
                    await self._async_store_measures(shower, measures)

                for measure, resident, mood in claimed_events:
                    self.hass.bus.async_fire(
                        EVENT_SHOWER_FINISHED,
                        {
                            "device_id": shower.device_id,
                            "chuveiro": shower.name,
                            "morador": resident,
                            "humor": mood,
                            **measure.as_event_data(),
                        },
                    )
        except ZagonelAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ZagonelError as err:
            raise UpdateFailed(str(err)) from err
        return self.showers

    @callback
    def _claim_measure(self, shower: Shower, measure: Measure) -> None:
        """Associate any pending resident/mood with a newly arrived shower measure."""
        shower.last_resident = shower.pending_resident
        shower.last_mood = shower.pending_mood
        detected = shower.session_start if shower.awaiting_measure else None
        shower.awaiting_measure = False
        shower.pending_resident = None
        shower.pending_mood = None
        shower.pending_set_at = None
        if self.db is not None:
            self._queue.append(
                measure_row(
                    measure,
                    shower.device_id,
                    shower.name,
                    shower.last_resident,
                    shower.last_mood,
                    detected,
                )
            )
            self._save_queue()

    async def _async_store_measures(
        self, shower: Shower, measures: list[Measure]
    ) -> None:
        assert self.db is not None
        rows = [measure_row(m, shower.device_id, shower.name) for m in measures]
        queue_snapshot = list(self._queue)
        need_resident_lookup = (
            shower.last_resident is None and shower.last_measure is not None
        )
        last_measure_id = (
            shower.last_measure.id if need_resident_lookup and shower.last_measure else None
        )
        try:
            committed, resident_info, totals = await self.hass.async_add_executor_job(
                lambda: self.db.sync_cycle(  # type: ignore[union-attr]
                    ensure_schema=not self.db_ok,
                    queued_rows=queue_snapshot,
                    measure_rows=rows,
                    shower_id=shower.device_id,
                    last_measure_id=last_measure_id,
                    month_start=shower.month_start,
                )
            )
            self.db_ok = True
            for committed_row in queue_snapshot[:committed]:
                if committed_row in self._queue:
                    self._queue.remove(committed_row)
            if need_resident_lookup:
                shower.last_resident, shower.last_mood = resident_info
            if shower.month_start is not None:
                shower.residents_month = totals
        except pymysql.Error as err:
            if self.db_ok:
                LOGGER.warning(
                    "Failed to write to shower database (%s); keeping %d item(s) queued",
                    err,
                    len(self._queue),
                )
            self.db_ok = False
        self._save_queue()

    @callback
    def _update_statistics(self, shower: Shower, measures: list[Measure]) -> None:
        if (since := self.stats.add(shower.device_id, measures)) is not None:
            self.stats.publish(shower.device_id, shower.name, since)

    @callback
    def _save_queue(self) -> None:
        if self.db is not None:
            self._queue_dirty = True
            self._store.async_delay_save(self._queue_for_save, 1)

    def _queue_for_save(self) -> list[dict[str, Any]]:
        self._queue_dirty = False
        return self._queue

    def canonical_resident(self, name: str) -> str:
        """Resolve a resident name case-insensitively against the configured list."""
        wanted = name.strip().casefold()
        for resident in [*self.residents, UNIDENTIFIED]:
            if resident.casefold() == wanted:
                return resident
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_resident",
            translation_placeholders={
                "resident": name,
                "residents": ", ".join(self.residents),
            },
        )

    async def async_set_resident_for(
        self, measure_id: str, resident: str, mood: str | None
    ) -> int:
        """Update the resident/mood for a specific historical measure ID in the database."""
        resident = self.canonical_resident(resident)
        mood = mood.strip().lower() if mood else None
        if self.db is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="db_not_configured",
            )
        try:
            changed = await self.hass.async_add_executor_job(
                self.db.set_resident, measure_id, resident, mood
            )
            for shower in self.showers.values():
                if (
                    shower.last_measure is not None
                    and shower.last_measure.id == measure_id
                ):
                    shower.last_resident = resident
                    shower.last_mood = mood or shower.last_mood
                if shower.month_start is not None:
                    shower.residents_month = await self.hass.async_add_executor_job(
                        self.db.month_totals, shower.device_id, shower.month_start
                    )
        except pymysql.Error as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="db_write_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        if not changed:
            LOGGER.warning(
                "Shower %s not found in database (or already attributed to %s)",
                measure_id,
                resident,
            )
        self.async_update_listeners()
        return changed

    async def async_set_resident(
        self, shower_id: str | None, resident: str | None, mood: str | None
    ) -> None:
        """Assign resident/mood to the active, upcoming, or most recent shower."""
        resident = self.canonical_resident(resident) if resident else None
        mood = mood.strip().lower() if mood else None
        targets = (
            [self.showers[shower_id]]
            if shower_id in self.showers
            else list(self.showers.values())
        )
        now = dt_util.utcnow()
        for shower in targets:
            if shower.running or shower.awaiting_measure:
                shower.pending_resident = resident or shower.pending_resident
                shower.pending_mood = mood or shower.pending_mood
                shower.pending_set_at = now
                continue
            if shower.last_measure is None:
                # Allow pre-assigning a resident right before the shower starts.
                shower.pending_resident = resident or shower.pending_resident
                shower.pending_mood = mood or shower.pending_mood
                shower.pending_set_at = now
                continue
            shower.last_resident = resident or shower.last_resident or UNIDENTIFIED
            shower.last_mood = mood or shower.last_mood
            if self.db is not None:
                try:
                    await self.hass.async_add_executor_job(
                        self.db.set_resident,
                        shower.last_measure.id,
                        shower.last_resident,
                        shower.last_mood,
                    )
                    if shower.month_start is not None:
                        shower.residents_month = (
                            await self.hass.async_add_executor_job(
                                self.db.month_totals,
                                shower.device_id,
                                shower.month_start,
                            )
                        )
                except pymysql.Error as err:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="db_write_failed",
                        translation_placeholders={"error": str(err)},
                    ) from err
        self.async_update_listeners()

    @callback
    def _handle_mqtt_connection(self, connected: bool) -> None:
        self.mqtt_connected = connected
        self.async_update_listeners()

    @callback
    def _sync_device_registry(self, shower: Shower) -> None:
        """Update firmware/hardware versions and MAC connections in the Device Registry."""
        registry = dr.async_get(self.hass)
        if hasattr(registry, "async_get_device_by_identifier"):
            device = registry.async_get_device_by_identifier(
                (DOMAIN, shower.device_id), self.config_entry.entry_id
            )
        else:
            device = registry.async_get_device(identifiers={(DOMAIN, shower.device_id)})
        if device is None:
            return
        updates: dict[str, Any] = {}
        sw_version = shower.chars.get("Fw_Version")
        hw_version = shower.chars.get("Hw_Version")
        if sw_version and device.sw_version != str(sw_version):
            updates["sw_version"] = str(sw_version)
        if hw_version and device.hw_version != str(hw_version):
            updates["hw_version"] = str(hw_version)
        new_conns = set(device.connections)
        for mac in shower.mac_addresses:
            new_conns.add((dr.CONNECTION_NETWORK_MAC, dr.format_mac(mac)))
        if new_conns != set(device.connections):
            updates["new_connections"] = new_conns
        if updates:
            registry.async_update_device(device.id, **updates)

    @callback
    def _handle_mqtt_message(self, device_id: str, data: dict[str, Any]) -> None:
        shower = self.showers.get(device_id)
        if shower is None:
            return
        kind = data.get("Type")
        if kind == "Chars":
            shower.chars.update({k: v for k, v in data.items() if k != "Type"})
            self._sync_device_registry(shower)
            # The shower only emits Chars once water stops flowing; use it for prompt
            # stop detection (with a short grace window against in-flight start packets).
            if (
                shower.running
                and shower.session_start is not None
                and (dt_util.utcnow() - shower.session_start).total_seconds() >= 3
            ):
                if cancel := self._off_timers.pop(shower.device_id, None):
                    cancel()
                self._set_stopped(shower)
        elif kind == "Status":
            shower.status = data
            shower.last_status = dt_util.utcnow()
            self._mark_running(shower, data.get("St") == "RUN")
        else:
            return
        self.async_update_listeners()

    @callback
    def _mark_running(self, shower: Shower, running: bool) -> None:
        if cancel := self._off_timers.pop(shower.device_id, None):
            cancel()
        if running and not shower.running:
            now = dt_util.utcnow()
            was_awaiting = shower.awaiting_measure
            shower.running = True
            shower.session_start = now
            shower.awaiting_measure = True
            # Keep a recently pre-assigned resident (or one from a paused bath awaiting its measure).
            if not was_awaiting and (
                shower.pending_set_at is None
                or (now - shower.pending_set_at).total_seconds()
                > PENDING_RESIDENT_TTL_SECONDS
            ):
                shower.pending_resident = None
                shower.pending_mood = None
                shower.pending_set_at = None
            self.hass.bus.async_fire(
                EVENT_SHOWER_STARTED,
                {
                    "device_id": shower.device_id,
                    "chuveiro": shower.name,
                    "temperatura_alvo_c": shower.live("Ts"),
                },
            )
        if not running:
            self._set_stopped(shower)
            return
        self._off_timers[shower.device_id] = async_call_later(
            self.hass, RUNNING_TIMEOUT, self._timeout_callback(shower)
        )

    def _timeout_callback(self, shower: Shower) -> Callable[[datetime], None]:
        @callback
        def _expired(_now: datetime) -> None:
            self._off_timers.pop(shower.device_id, None)
            self._set_stopped(shower)
            self.async_update_listeners()

        return _expired

    @callback
    def _set_stopped(self, shower: Shower) -> None:
        if not shower.running:
            return
        shower.running = False
        for cancel in self._fetch_timers.pop(shower.device_id, []):
            cancel()
        timers: list[CALLBACK_TYPE] = []
        for delay in MEASURE_FETCH_DELAYS:

            @callback
            def _run_refresh(
                _now: datetime,
                dev_id: str = shower.device_id,
            ) -> None:
                self.hass.async_create_task(self.async_request_refresh())

            timers.append(async_call_later(self.hass, delay, _run_refresh))
        self._fetch_timers[shower.device_id] = timers
        if shower.pending_commands:
            self._schedule_pending_flush(shower)

    @callback
    def _schedule_pending_flush(self, shower: Shower) -> None:
        """Send queued commands shortly after the shower stops."""
        if cancel := self._pending_flush_timers.pop(shower.device_id, None):
            cancel()

        @callback
        def _flush(_now: datetime) -> None:
            self._pending_flush_timers.pop(shower.device_id, None)
            self._flush_pending_commands(shower)

        self._pending_flush_timers[shower.device_id] = async_call_later(
            self.hass, 2.0, _flush
        )

    @callback
    def _flush_pending_commands(self, shower: Shower) -> None:
        """Transmit any commands queued while the shower was running."""
        if shower.running or self.mqtt is None or not self.mqtt_connected:
            return
        queued = dict(shower.pending_commands)
        if not queued:
            return
        shower.pending_commands.clear()
        sent = False
        for command, value in queued.items():
            try:
                self.mqtt.send_command(shower.device_id, command, value)
                sent = True
            except ConnectionError as err:
                LOGGER.warning(
                    "Failed to send queued command %s to %s: %s",
                    command,
                    shower.name,
                    err,
                )
                shower.pending_commands[command] = value
        if sent:
            self._schedule_command_refresh()
        self.async_update_listeners()

    @callback
    def start_history_import(self) -> None:
        """Start a background task to import historical showers from the Zagonel cloud."""
        if self.importing:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="import_already_running",
            )
        self.importing = True
        self.config_entry.async_create_background_task(
            self.hass, self._async_import_history(), f"{DOMAIN}_import_history"
        )

    def _notify_import(self, message: str) -> None:
        persistent_notification.async_create(
            self.hass,
            message,
            title="Zagonel Smart Banho - History",
            notification_id=f"{DOMAIN}_importacao",
        )

    async def _async_import_history(self) -> None:
        imported = failed = 0
        try:
            for shower in self.showers.values():
                ids = await self.api.get_measure_ids(shower.device_id)
                in_stats = self.stats.known_ids(shower.device_id)
                in_db = (
                    await self.hass.async_add_executor_job(
                        self.db.existing_ids, shower.device_id
                    )
                    if self.db is not None
                    else None
                )
                missing = [
                    i
                    for i in ids
                    if i not in in_stats or (in_db is not None and i not in in_db)
                ]
                self._notify_import(
                    f"{shower.name}: {len(ids)} showers in cloud, {len(missing)} to import. "
                    "This may take a few minutes."
                )
                measures: list[Measure] = []
                rows: list[dict[str, Any]] = []
                for index, measure_id in enumerate(missing, 1):
                    try:
                        measure = await self.api.get_measure(measure_id)
                    except ZagonelError as err:
                        failed += 1
                        LOGGER.debug("Shower %s not imported: %s", measure_id, err)
                        measure = None
                    if measure is not None:
                        measures.append(measure)
                        imported += 1
                        if in_db is not None and measure.id not in in_db:
                            rows.append(
                                measure_row(measure, shower.device_id, shower.name)
                            )
                    if self.db is not None and (
                        len(rows) >= IMPORT_BATCH or (index == len(missing) and rows)
                    ):
                        await self.hass.async_add_executor_job(
                            self.db.insert_ignore, rows
                        )
                        rows = []
                    if index % 250 == 0:
                        self._update_statistics(shower, measures)
                        self._notify_import(
                            f"{shower.name}: {index} of {len(missing)} showers processed..."
                        )
                    await asyncio.sleep(IMPORT_DELAY)
                self._update_statistics(shower, measures)
                if self.db is not None and shower.month_start is not None:
                    shower.residents_month = await self.hass.async_add_executor_job(
                        self.db.month_totals, shower.device_id, shower.month_start
                    )
            message = (
                f"Import finished: {imported} historical showers imported. "
                "They are now available in the Energy dashboard."
            )
            if failed:
                message += (
                    f" {failed} could not be fetched from the cloud; run the import "
                    "again to retry."
                )
            self._notify_import(message)
        except (ZagonelError, pymysql.Error) as err:
            LOGGER.warning("History import interrupted: %s", err)
            self._notify_import(
                f"Import interrupted ({err}). {imported} showers were imported; "
                "run again to continue."
            )
        finally:
            self.importing = False
            self.async_update_listeners()

    def can_send(self, shower: Shower) -> bool:
        """Return True if the shower can currently accept control commands."""
        return self.mqtt is not None and self.mqtt_connected and not shower.running

    async def async_send(
        self,
        shower: Shower,
        command: str,
        value: Any,
        *,
        queue_if_running: bool = False,
    ) -> None:
        """Send a control command via MQTT (or queue it while running when allowed)."""
        if self.mqtt is None or not self.mqtt_connected:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="mqtt_disconnected",
            )
        if shower.running:
            if queue_if_running:
                shower.pending_commands[command] = value
                self.async_update_listeners()
                return
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="shower_running",
            )
        try:
            self.mqtt.send_command(shower.device_id, command, value)
        except ConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        shower.pending_commands.pop(command, None)
        self._schedule_command_refresh()

    @callback
    def _schedule_command_refresh(self) -> None:
        """Debounce a getChars refresh shortly after a command so the UI updates quickly."""
        if self._command_refresh_timer is not None:
            self._command_refresh_timer()

        @callback
        def _refresh(_now: datetime) -> None:
            self._command_refresh_timer = None
            self.request_chars()

        self._command_refresh_timer = async_call_later(
            self.hass, REFRESH_AFTER_COMMAND_DELAY, _refresh
        )

    def request_chars(self) -> None:
        """Trigger an immediate MQTT getChars request."""
        if self.mqtt is not None:
            self.mqtt.request_chars()

    def request_status(self) -> None:
        """Trigger an immediate MQTT getStatus request for all showers."""
        if self.mqtt is not None:
            self.mqtt.request_status()
