"""Optional MariaDB/MySQL storage for showers and resident attribution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pymysql

from .api import Measure
from .const import UNIDENTIFIED

SCHEMA = """
CREATE TABLE IF NOT EXISTS banhos (
    id VARCHAR(32) NOT NULL PRIMARY KEY,
    chuveiro_id VARCHAR(32) NOT NULL,
    chuveiro VARCHAR(100) NOT NULL,
    inicio DATETIME NULL,
    inicio_nuvem DATETIME NOT NULL,
    duracao_s INT NOT NULL,
    agua_l DECIMAL(8,2) NOT NULL,
    vazao_l_min DECIMAL(6,2) NOT NULL,
    energia_kwh DECIMAL(9,4) NOT NULL,
    potencia_w INT NOT NULL,
    custo DECIMAL(8,2) NOT NULL,
    temperatura_c DECIMAL(4,1) NOT NULL,
    temperatura_alvo_c DECIMAL(4,1) NOT NULL,
    temperatura_entrada_c DECIMAL(4,1) NOT NULL,
    tensao_v DECIMAL(5,1) NOT NULL,
    incompleto TINYINT(1) NOT NULL DEFAULT 0,
    morador VARCHAR(50) NOT NULL DEFAULT 'Não identificado',
    humor VARCHAR(20) NULL,
    registrado_em DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_morador (morador),
    KEY idx_inicio_nuvem (inicio_nuvem),
    KEY idx_chuveiro (chuveiro_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def _utc_naive(value: datetime | None) -> datetime | None:
    """Convert an aware datetime to a naive UTC datetime for MySQL DATETIME columns."""
    if value is None:
        return None
    return value.astimezone(UTC).replace(tzinfo=None)


def measure_row(
    measure: Measure,
    shower_id: str,
    shower_name: str,
    morador: str | None = None,
    humor: str | None = None,
    detected_start: datetime | None = None,
) -> dict[str, Any]:
    """Build a database row dictionary from a Measure instance."""
    return {
        "id": measure.id,
        "chuveiro_id": shower_id,
        "chuveiro": shower_name,
        "inicio": _utc_naive(detected_start),
        "inicio_nuvem": _utc_naive(measure.start),
        "duracao_s": measure.duration_s,
        "agua_l": round(measure.water_l, 2),
        "vazao_l_min": round(measure.flow_l_min, 2),
        "energia_kwh": round(measure.energy_kwh, 4),
        "potencia_w": round(measure.power_w),
        "custo": round(measure.cost, 2),
        "temperatura_c": round(measure.temperature_c, 1),
        "temperatura_alvo_c": round(measure.target_temperature_c, 1),
        "temperatura_entrada_c": round(measure.inlet_temperature_c, 1),
        "tensao_v": round(measure.voltage_v, 1),
        "incompleto": int(measure.incomplete),
        "morador": morador or UNIDENTIFIED,
        "humor": humor or None,
    }


def _upsert_with_resident_cur(cur: Any, row: dict[str, Any]) -> None:
    cols = list(row)
    sql = (
        f"INSERT INTO banhos ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
        "ON DUPLICATE KEY UPDATE morador = VALUES(morador), humor = VALUES(humor), "
        "inicio = COALESCE(VALUES(inicio), inicio)"
    )
    cur.execute(sql, tuple(row[c] for c in cols))


def _insert_ignore_cur(cur: Any, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    cols = list(rows[0])
    sql = (
        f"INSERT IGNORE INTO banhos ({', '.join(cols)}) "
        f"VALUES ({', '.join(['%s'] * len(cols))})"
    )
    return cur.executemany(sql, [tuple(r[c] for c in cols) for r in rows])


def _resident_of_cur(cur: Any, measure_id: str) -> tuple[str | None, str | None]:
    cur.execute("SELECT morador, humor FROM banhos WHERE id = %s", (measure_id,))
    row = cur.fetchone()
    return (row[0], row[1]) if row else (None, None)


def _month_totals_cur(
    cur: Any, shower_id: str, month_start: datetime
) -> dict[str, dict[str, float]]:
    cur.execute(
        "SELECT morador, COUNT(*), SUM(duracao_s), SUM(agua_l), SUM(energia_kwh), SUM(custo) "
        "FROM banhos WHERE chuveiro_id = %s AND inicio_nuvem >= %s GROUP BY morador",
        (shower_id, _utc_naive(month_start)),
    )
    return {
        morador: {
            "count": int(count),
            "duration_s": int(duration or 0),
            "water_l": float(water or 0),
            "energy_kwh": float(energy or 0),
            "cost": float(cost or 0),
        }
        for morador, count, duration, water, energy, cost in cur.fetchall()
    }


class BanhoDB:
    """Thin synchronous wrapper; every method must run in the Home Assistant executor."""

    def __init__(
        self, host: str, port: int, database: str, user: str, password: str
    ) -> None:
        self._params = {
            "host": host,
            "port": port,
            "database": database,
            "user": user,
            "password": password,
            "charset": "utf8mb4",
            "connect_timeout": 10,
            "read_timeout": 20,
            "write_timeout": 20,
            "autocommit": True,
        }

    def _connect(self) -> pymysql.connections.Connection:
        return pymysql.connect(**self._params)

    def setup(self) -> None:
        """Create the showers table if it does not already exist."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(SCHEMA)

    def sync_cycle(
        self,
        *,
        ensure_schema: bool,
        queued_rows: list[dict[str, Any]],
        measure_rows: list[dict[str, Any]],
        shower_id: str,
        last_measure_id: str | None,
        month_start: datetime | None,
    ) -> tuple[int, tuple[str | None, str | None], dict[str, dict[str, float]]]:
        """Execute a full periodic DB sync using a single MySQL connection."""
        committed = 0
        resident_info: tuple[str | None, str | None] = (None, None)
        totals: dict[str, dict[str, float]] = {}
        with self._connect() as conn, conn.cursor() as cur:
            if ensure_schema:
                cur.execute(SCHEMA)
            for row in queued_rows:
                _upsert_with_resident_cur(cur, row)
                committed += 1
            _insert_ignore_cur(cur, measure_rows)
            if last_measure_id is not None:
                resident_info = _resident_of_cur(cur, last_measure_id)
            if month_start is not None:
                totals = _month_totals_cur(cur, shower_id, month_start)
        return committed, resident_info, totals

    def insert_ignore(self, rows: list[dict[str, Any]]) -> int:
        """Insert rows, ignoring entries whose primary key already exists."""
        if not rows:
            return 0
        with self._connect() as conn, conn.cursor() as cur:
            return _insert_ignore_cur(cur, rows)

    def upsert_with_resident(self, row: dict[str, Any]) -> None:
        """Insert a row or update its resident, mood, and detected start time."""
        with self._connect() as conn, conn.cursor() as cur:
            _upsert_with_resident_cur(cur, row)

    def set_resident(self, measure_id: str, morador: str, humor: str | None) -> int:
        """Update the resident and optional mood for a specific shower ID."""
        with self._connect() as conn, conn.cursor() as cur:
            return cur.execute(
                "UPDATE banhos SET morador = %s, humor = COALESCE(%s, humor) WHERE id = %s",
                (morador, humor or None, measure_id),
            )

    def existing_ids(self, shower_id: str) -> set[str]:
        """Return all stored measure IDs for a given shower."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM banhos WHERE chuveiro_id = %s", (shower_id,))
            return {row[0] for row in cur.fetchall()}

    def resident_of(self, measure_id: str) -> tuple[str | None, str | None]:
        """Return the stored (resident, mood) pair for a measure ID."""
        with self._connect() as conn, conn.cursor() as cur:
            return _resident_of_cur(cur, measure_id)

    def month_totals(
        self, shower_id: str, month_start: datetime
    ) -> dict[str, dict[str, float]]:
        """Aggregate monthly shower totals grouped by resident."""
        with self._connect() as conn, conn.cursor() as cur:
            return _month_totals_cur(cur, shower_id, month_start)
