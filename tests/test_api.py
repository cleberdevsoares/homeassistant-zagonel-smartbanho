"""Unit tests for the REST API client and measure parser."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.zagonel_smartbanho.api import (
    ZagonelApi,
    ZagonelAuthError,
    ZagonelError,
    parse_measure,
    raw_power_to_watts,
)


class _FakeResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._payload = payload

    async def json(self, content_type: Any = None) -> Any:
        return self._payload

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None


def test_raw_power_to_watts_supports_custom_wattage() -> None:
    assert raw_power_to_watts(65535, 220000) == pytest.approx(7500.0)
    assert raw_power_to_watts(65535, 220000, power_220v=6800) == pytest.approx(6800.0)
    assert raw_power_to_watts(65535, 127000) == pytest.approx(5500.0)
    assert raw_power_to_watts(65535, 127000, power_127v=4500) == pytest.approx(4500.0)


def test_parse_measure_valid_and_custom_power() -> None:
    raw = {
        "_id": "6b3555bd54f6dc042b467b7d",
        "startTime": 1767120920059,
        "Du": 600,
        "Va": 220000,
        "Pa": 32767.5,
        "Ft": 45000,
        "Fa": 4500,
        "Ta": 38500,
        "Tr": 39000,
        "Ti": 24000,
        "Fd": 0,
    }
    measure = parse_measure(raw, energy_price=1.0, water_price=0.01, power_220v=6800)
    assert measure is not None
    assert measure.id == "6b3555bd54f6dc042b467b7d"
    assert measure.duration_s == 600
    assert measure.water_l == pytest.approx(45.0)
    assert measure.power_w == pytest.approx(3400.0)
    assert measure.energy_kwh == pytest.approx(3.4 * 600 / 3600)
    assert measure.cost == pytest.approx(measure.energy_kwh * 1.0 + 45.0 * 0.01)
    assert measure.incomplete is False


def test_parse_measure_rejects_missing_id_or_zero_timestamp() -> None:
    assert parse_measure({"startTime": 1767120920059}, 1.0, 0.01) is None
    assert parse_measure({"_id": "abc", "startTime": 0}, 1.0, 0.01) is None
    assert parse_measure({"_id": "abc"}, 1.0, 0.01) is None


async def test_login_auth_error_and_server_error() -> None:
    from unittest.mock import patch

    session = MagicMock()
    session.post.return_value = _FakeResponse(401, {})
    api = ZagonelApi(session, "a@b.com", "wrong")
    with pytest.raises(ZagonelAuthError):
        await api.login()

    session.post.return_value = _FakeResponse(500, {})
    with (
        patch("custom_components.zagonel_smartbanho.api.RETRY_DELAYS", (0.0, 0.0)),
        pytest.raises(ZagonelError),
    ):
        await api.login()


async def test_concurrent_relogin_uses_lock() -> None:
    login_calls = 0

    def _post(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        nonlocal login_calls
        login_calls += 1
        return _FakeResponse(
            200,
            {
                "token": f"tok-{login_calls}",
                "userId": "user-1",
                "userName": "Tester",
                "energyPrice": 0.9,
                "waterPrice": 0.02,
            },
        )

    session = MagicMock()
    session.post.side_effect = _post
    api = ZagonelApi(session, "a@b.com", "secret")
    await api.login()
    assert login_calls == 1
    old_token = api._token

    # Two concurrent callers report the same expired token; only one login should run.
    await asyncio.gather(
        api.login(failed_token=old_token),
        api.login(failed_token=old_token),
    )
    assert login_calls == 2


async def test_get_measures_since_skips_malformed_items() -> None:
    session = MagicMock()
    session.post.return_value = _FakeResponse(
        200, {"token": "t1", "userId": "u1", "energyPrice": 1.0, "waterPrice": 0.0}
    )
    session.get.return_value = _FakeResponse(
        200,
        {
            "measures": [
                {"_id": "m1", "startTime": 1767120920059, "Du": 60, "Va": 220000, "Pa": 65535},
                {"_id": "bad_ts", "startTime": 0},
                {"startTime": 1767120920059},
                "not-a-dict",
            ]
        },
    )
    api = ZagonelApi(session, "a@b.com", "secret", power_220v=6800)
    measures = await api.get_measures_since("dev1", datetime(2026, 12, 1, tzinfo=UTC))
    assert [m.id for m in measures] == ["m1"]
    assert measures[0].power_w == pytest.approx(6800.0)


async def test_get_retries_transient_network_errors_before_failing() -> None:
    from unittest.mock import patch

    import aiohttp

    calls = 0

    def _flaky_get(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise aiohttp.ClientError("temporary TLS failure")
        return _FakeResponse(200, {"showers": [{"_id": "s1"}]})

    session = MagicMock()
    session.post.return_value = _FakeResponse(
        200, {"token": "t1", "userId": "u1", "energyPrice": 1.0, "waterPrice": 0.0}
    )
    session.get.side_effect = _flaky_get
    api = ZagonelApi(session, "a@b.com", "secret")

    with patch("custom_components.zagonel_smartbanho.api.RETRY_DELAYS", (0.0, 0.0)):
        showers = await api.get_showers()
    assert showers == [{"_id": "s1"}]
    assert calls == 3

    # Always failing exhausts retries and raises ZagonelError
    session.get.side_effect = aiohttp.ClientError("still down")
    with (
        patch("custom_components.zagonel_smartbanho.api.RETRY_DELAYS", (0.0, 0.0)),
        pytest.raises(ZagonelError),
    ):
        await api.get_showers()

    # Transient HTTP 500 on GET and ClientError/500 on login also retry and recover
    get_calls = 0

    def _flaky_500(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        nonlocal get_calls
        get_calls += 1
        if get_calls == 1:
            return _FakeResponse(500, {})
        return _FakeResponse(200, {"showers": [{"_id": "s2"}]})

    session.get.side_effect = _flaky_500
    with patch("custom_components.zagonel_smartbanho.api.RETRY_DELAYS", (0.0, 0.0)):
        assert await api.get_showers() == [{"_id": "s2"}]
    assert get_calls == 2

    login_calls = 0

    def _flaky_login(*_args: Any, **_kwargs: Any) -> _FakeResponse:
        nonlocal login_calls
        login_calls += 1
        if login_calls == 1:
            raise aiohttp.ClientError("temporary TLS failure")
        if login_calls == 2:
            return _FakeResponse(503, {})
        return _FakeResponse(200, {"token": "t-ok", "userId": "u1"})

    session.post.side_effect = _flaky_login
    api2 = ZagonelApi(session, "a@b.com", "secret")
    with patch("custom_components.zagonel_smartbanho.api.RETRY_DELAYS", (0.0, 0.0)):
        await api2.login()
    assert api2._token == "t-ok"
    assert login_calls == 3
