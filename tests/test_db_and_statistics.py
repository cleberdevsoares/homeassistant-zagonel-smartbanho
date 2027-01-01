"""Unit tests for BanhoDB and BanhoStatistics."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

from custom_components.zagonel_smartbanho.api import Measure
from custom_components.zagonel_smartbanho.db import BanhoDB, measure_row
from custom_components.zagonel_smartbanho.statistics import BanhoStatistics, statistic_id


def _sample_measure(mid: str = "m1", hour: int = 10) -> Measure:
    return Measure(
        id=mid,
        start=datetime(2026, 12, 30, hour, 15, tzinfo=UTC),
        duration_s=300,
        water_l=30.0,
        flow_l_min=6.0,
        temperature_c=38.0,
        target_temperature_c=38.0,
        inlet_temperature_c=24.0,
        voltage_v=220.0,
        power_w=5000.0,
        energy_kwh=0.4167,
        cost=0.65,
        incomplete=False,
    )


def test_measure_row_and_sync_cycle_uses_single_connection() -> None:
    db = BanhoDB("127.0.0.1", 3306, "banhos", "user", "pass")
    m = _sample_measure()
    row = measure_row(m, "dev1", "Suite", morador="Alice", humor="good")
    assert row["id"] == "m1"
    assert row["morador"] == "Alice"
    assert row["inicio_nuvem"].tzinfo is None

    fake_cur = MagicMock()
    fake_cur.__enter__.return_value = fake_cur
    fake_cur.fetchone.return_value = ("Alice", "good")
    fake_cur.fetchall.return_value = [("Alice", 2, 600, 60.0, 0.8334, 1.30)]

    fake_conn = MagicMock()
    fake_conn.__enter__.return_value = fake_conn
    fake_conn.cursor.return_value = fake_cur

    with patch("custom_components.zagonel_smartbanho.db.pymysql.connect", return_value=fake_conn) as mock_connect:
        committed, resident_info, totals = db.sync_cycle(
            ensure_schema=True,
            queued_rows=[row],
            measure_rows=[row],
            shower_id="dev1",
            last_measure_id="m1",
            month_start=datetime(2026, 12, 1, tzinfo=UTC),
        )
        assert mock_connect.call_count == 1
        assert committed == 1
        assert resident_info == ("Alice", "good")
        assert totals["Alice"]["count"] == 2
        assert totals["Alice"]["water_l"] == 60.0


async def test_statistics_deduplicates_publishes_and_flushes(fake_hass: MagicMock) -> None:
    stats = BanhoStatistics(fake_hass, "entry1")
    await stats.async_load()
    m1 = _sample_measure("m1", hour=10)
    m2 = _sample_measure("m2", hour=11)

    earliest = stats.add("DEV1", [m1, m2])
    assert earliest == datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    # Duplicate addition returns None
    assert stats.add("DEV1", [m1]) is None
    assert stats.known_ids("DEV1") == {"m1", "m2"}
    assert statistic_id("DEV1", "energia") == "zagonel_smartbanho:dev1_energia"

    with patch(
        "custom_components.zagonel_smartbanho.statistics.async_add_external_statistics"
    ) as mock_add:
        stats.publish("DEV1", "Suite", earliest)
        assert mock_add.call_count == 3

    # Flush persists pending data immediately
    await stats.async_flush()
    assert len(stats._store.save_calls) == 1
    # Second flush is a no-op since dirty flag was cleared
    await stats.async_flush()
    assert len(stats._store.save_calls) == 1
