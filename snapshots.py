"""Weekly project portfolio snapshot capture and read service."""
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from psycopg.pq import TransactionStatus

import executive


def iso_week_start(as_of: date) -> date:
    """Return the ISO Monday for the week containing as_of."""
    return as_of - timedelta(days=as_of.weekday())


def _fmt_dec(val) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _fmt_ratio(val) -> str | None:
    if val is None:
        return None
    return str(Decimal(str(val)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _to_dec_or_none(val) -> Decimal | None:
    if val is None:
        return None
    return Decimal(str(val))


def capture_weekly_snapshot(read_conn, write_conn, as_of: date) -> dict:
    """Compute summary via read_conn (read-only) and upsert weekly snapshots via write_conn.

    An older as_of_date never overwrites a newer one in the same ISO week.
    captured_at is refreshed whenever a row is inserted or updated.
    """
    week_start = iso_week_start(as_of)
    summary = executive.compute_executive_summary(read_conn, as_of)
    projects = summary["projects"]

    upserted = 0
    with write_conn.transaction():
        with write_conn.cursor() as cur:
            for p in projects:
                adv = p["advanced_analytics"]
                cur.execute(
                    """
                    INSERT INTO project_weekly_snapshots (
                        proj_id, week_start, as_of_date, health,
                        planned_progress_pct, actual_progress_pct,
                        bac, actual_cost, spi, cpi, captured_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                    ON CONFLICT (proj_id, week_start) DO UPDATE SET
                        as_of_date = EXCLUDED.as_of_date,
                        health = EXCLUDED.health,
                        planned_progress_pct = EXCLUDED.planned_progress_pct,
                        actual_progress_pct = EXCLUDED.actual_progress_pct,
                        bac = EXCLUDED.bac,
                        actual_cost = EXCLUDED.actual_cost,
                        spi = EXCLUDED.spi,
                        cpi = EXCLUDED.cpi,
                        captured_at = CURRENT_TIMESTAMP
                    WHERE EXCLUDED.as_of_date >= project_weekly_snapshots.as_of_date
                    """,
                    (
                        p["proj_id"],
                        week_start,
                        as_of,
                        p["health"],
                        _to_dec_or_none(p["planned_progress_pct"]),
                        _to_dec_or_none(p["actual_progress_pct"]),
                        _to_dec_or_none(p["bac"]),
                        _to_dec_or_none(p["actual_cost"]),
                        _to_dec_or_none(adv["spi"]),
                        _to_dec_or_none(adv["cpi"]),
                    ),
                )
                upserted += cur.rowcount

    return {
        "week_start": week_start.isoformat(),
        "as_of_date": as_of.isoformat(),
        "projects_total": len(projects),
        "rows_written": upserted,
    }


def get_project_snapshots(conn, proj_id: int) -> tuple[bool, list[dict]]:
    """Fetch weekly snapshots for a project. Returns (table_available, rows)."""
    if conn.info.transaction_status == TransactionStatus.IDLE:
        conn.read_only = True
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.project_weekly_snapshots') IS NOT NULL")
        available = bool(cur.fetchone()[0])
        if not available:
            return False, []

        cur.execute(
            """
            SELECT week_start, as_of_date, health,
                   planned_progress_pct, actual_progress_pct,
                   bac, actual_cost, spi, cpi, captured_at
            FROM project_weekly_snapshots
            WHERE proj_id = %s
            ORDER BY week_start ASC
            """,
            (proj_id,),
        )
        rows = cur.fetchall()

    return True, [
        {
            "week_start": r[0].isoformat(),
            "as_of_date": r[1].isoformat(),
            "health": r[2],
            "planned_progress_pct": _fmt_dec(r[3]),
            "actual_progress_pct": _fmt_dec(r[4]),
            "bac": _fmt_dec(r[5]),
            "actual_cost": _fmt_dec(r[6]),
            "spi": _fmt_ratio(r[7]),
            "cpi": _fmt_ratio(r[8]),
            "captured_at": r[9].isoformat() if r[9] else None,
        }
        for r in rows
    ]
