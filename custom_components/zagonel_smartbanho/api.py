"""REST client and measure parsing for Zagonel Smart Banho."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import aiohttp

from .const import (
    API_BASE,
    LOGGER,
    POWER_FACTOR_127V,
    POWER_FACTOR_220V,
    RAW_POWER_SCALE,
    VOLTAGE_THRESHOLD_MV,
)


class ZagonelError(Exception):
    """Generic API error."""


class ZagonelAuthError(ZagonelError):
    """Invalid credentials."""


RETRY_DELAYS = (2.0, 5.0)


def raw_power_to_watts(
    raw_power: float,
    voltage_mv: float,
    power_220v: float = POWER_FACTOR_220V,
    power_127v: float = POWER_FACTOR_127V,
) -> float:
    """Convert the shower's 16-bit raw power reading into watts."""
    factor = power_220v if voltage_mv > VOLTAGE_THRESHOLD_MV else power_127v
    return raw_power * factor / RAW_POWER_SCALE


@dataclass
class Measure:
    """One finished shower."""

    id: str
    start: datetime
    duration_s: int
    water_l: float
    flow_l_min: float
    temperature_c: float
    target_temperature_c: float
    inlet_temperature_c: float
    voltage_v: float
    power_w: float
    energy_kwh: float
    cost: float
    incomplete: bool

    def as_event_data(self) -> dict[str, Any]:
        """Return a serializable dictionary for event payloads and entity attributes."""
        return {
            "id": self.id,
            "inicio": self.start.isoformat(),
            "duracao_s": self.duration_s,
            "agua_l": round(self.water_l, 1),
            "vazao_l_min": round(self.flow_l_min, 2),
            "temperatura_c": round(self.temperature_c, 1),
            "temperatura_alvo_c": round(self.target_temperature_c, 1),
            "temperatura_entrada_c": round(self.inlet_temperature_c, 1),
            "tensao_v": round(self.voltage_v, 1),
            "potencia_w": round(self.power_w),
            "energia_kwh": round(self.energy_kwh, 3),
            "custo": round(self.cost, 2),
            "incompleto": self.incomplete,
        }


def _num(raw: dict[str, Any], key: str) -> float:
    """Extract a numeric value safely, defaulting to 0.0 on missing or invalid input."""
    try:
        return float(raw.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def parse_measure(
    raw: dict[str, Any],
    energy_price: float,
    water_price: float,
    power_220v: float = POWER_FACTOR_220V,
    power_127v: float = POWER_FACTOR_127V,
) -> Measure | None:
    """Parse a raw cloud measure payload, returning None if required fields are invalid."""
    raw_id = raw.get("_id") or raw.get("id")
    if not raw_id:
        LOGGER.debug("Skipping measure without ID: %r", raw)
        return None
    start_ms = int(_num(raw, "startTime") or _num(raw, "timestamp"))
    if start_ms <= 0:
        LOGGER.debug("Skipping measure %s with invalid timestamp: %r", raw_id, raw)
        return None

    duration = int(_num(raw, "Du"))
    voltage_mv = _num(raw, "Va")
    power_w = raw_power_to_watts(_num(raw, "Pa"), voltage_mv, power_220v, power_127v)
    energy_kwh = power_w / 1000 * duration / 3600
    water_l = _num(raw, "Ft") / 1000
    return Measure(
        id=str(raw_id),
        start=datetime.fromtimestamp(start_ms / 1000, tz=UTC),
        duration_s=duration,
        water_l=water_l,
        flow_l_min=_num(raw, "Fa") / 1000,
        temperature_c=_num(raw, "Ta") / 1000,
        target_temperature_c=_num(raw, "Tr") / 1000,
        inlet_temperature_c=_num(raw, "Ti") / 1000,
        voltage_v=voltage_mv / 1000,
        power_w=power_w,
        energy_kwh=energy_kwh,
        cost=energy_kwh * energy_price + water_l * water_price,
        incomplete=str(raw.get("Fd")) == "-1",
    )


class ZagonelApi:
    """Client for the Smart Banho cloud API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        power_220v: float = POWER_FACTOR_220V,
        power_127v: float = POWER_FACTOR_127V,
    ) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._power_220v = power_220v
        self._power_127v = power_127v
        self._token: str | None = None
        self._login_lock = asyncio.Lock()
        self.user_id: str | None = None
        self.user_name: str | None = None
        self.energy_price: float = 0.0
        self.water_price: float = 0.0

    async def login(self, *, failed_token: str | None = None) -> dict[str, Any]:
        """Authenticate against the Smart Banho API and cache the bearer token."""
        async with self._login_lock:
            # Skip duplicate re-authentication if another coroutine already refreshed the token.
            if (
                failed_token is not None
                and self._token is not None
                and self._token != failed_token
            ):
                return {"token": self._token, "userId": self.user_id}

            data: Any = None
            for attempt in range(len(RETRY_DELAYS) + 1):
                try:
                    async with self._session.post(
                        f"{API_BASE}/users/login",
                        json={"email": self._email, "password": self._password},
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        if resp.status in (400, 401, 403, 404):
                            raise ZagonelAuthError(
                                f"Login rejected (HTTP {resp.status})"
                            )
                        if resp.status >= 500:
                            if attempt < len(RETRY_DELAYS):
                                await asyncio.sleep(RETRY_DELAYS[attempt])
                                continue
                            raise ZagonelError(f"Login failed (HTTP {resp.status})")
                        if resp.status != 200:
                            raise ZagonelError(f"Login failed (HTTP {resp.status})")
                        data = await resp.json(content_type=None)
                        break
                except (aiohttp.ClientError, TimeoutError) as err:
                    if attempt < len(RETRY_DELAYS):
                        await asyncio.sleep(RETRY_DELAYS[attempt])
                        continue
                    raise ZagonelError(
                        f"Communication error during login: {err}"
                    ) from err

            if not isinstance(data, dict) or not data.get("token") or not data.get("userId"):
                raise ZagonelAuthError("Login response missing token or userId")
            self._token = data["token"]
            self.user_id = data["userId"]
            self.user_name = data.get("userName")
            self.energy_price = float(data.get("energyPrice") or 0)
            self.water_price = float(data.get("waterPrice") or 0)
            return data

    async def _get(self, path: str) -> Any:
        """Perform an authenticated GET request with token refresh and transient retries."""
        if self._token is None:
            await self.login()
        reauthenticated = False
        net_attempt = 0
        while True:
            token = self._token
            try:
                async with self._session.get(
                    f"{API_BASE}/{path}",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status in (401, 403):
                        if reauthenticated:
                            raise ZagonelAuthError(
                                "Token rejected after re-authentication"
                            )
                        reauthenticated = True
                        await self.login(failed_token=token)
                        continue
                    if resp.status >= 500:
                        if net_attempt < len(RETRY_DELAYS):
                            await asyncio.sleep(RETRY_DELAYS[net_attempt])
                            net_attempt += 1
                            continue
                        raise ZagonelError(f"GET {path} failed (HTTP {resp.status})")
                    if resp.status != 200:
                        raise ZagonelError(f"GET {path} failed (HTTP {resp.status})")
                    return await resp.json(content_type=None)
            except (aiohttp.ClientError, TimeoutError) as err:
                if net_attempt < len(RETRY_DELAYS):
                    await asyncio.sleep(RETRY_DELAYS[net_attempt])
                    net_attempt += 1
                    continue
                raise ZagonelError(f"Communication error on {path}: {err}") from err

    async def get_showers(self) -> list[dict[str, Any]]:
        """Return all showers registered to the authenticated user."""
        data = await self._get(f"showers/user/{self.user_id}")
        return data.get("showers", []) if isinstance(data, dict) else []

    async def get_measure_ids(self, shower_id: str) -> list[str]:
        """Return all historical measure IDs stored for a shower."""
        for shower in await self.get_showers():
            if (shower.get("_id") or shower.get("id")) == shower_id:
                return [str(m) for m in shower.get("measures", [])]
        return []

    async def get_measure(self, measure_id: str) -> Measure | None:
        """Fetch and parse a single historical shower measure."""
        data = await self._get(f"measures/{measure_id}")
        raw = data.get("measure") if isinstance(data, dict) else None
        if not isinstance(raw, dict):
            return None
        return parse_measure(
            raw, self.energy_price, self.water_price, self._power_220v, self._power_127v
        )

    async def get_measures_since(self, shower_id: str, since: datetime) -> list[Measure]:
        """Fetch and parse all measures for a shower since the given timestamp."""
        since_ms = int(since.timestamp() * 1000)
        data = await self._get(f"measures/shower/{shower_id}/{since_ms}")
        raw_list = data.get("measures", []) if isinstance(data, dict) else []
        measures: list[Measure] = []
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            parsed = parse_measure(
                raw, self.energy_price, self.water_price, self._power_220v, self._power_127v
            )
            if parsed is not None:
                measures.append(parsed)
        return measures
