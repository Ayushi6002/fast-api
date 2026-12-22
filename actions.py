"""Action Centre service and API router (built on existing executive alerts)."""
from datetime import date, datetime
import json
from typing import Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, model_validator

import executive
import portfolio_config

ActionStatus = Literal["Open", "In Progress", "Blocked", "Resolved"]

SEVERITY_CASE_SQL = """
    CASE a.severity
        WHEN 'Critical' THEN 0
        WHEN 'High' THEN 1
        WHEN 'Medium' THEN 2
        WHEN 'Low' THEN 3
        ELSE 4
    END
"""


class ActionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: int | None = None
    action_text: str | None = None
    due_date: date | None = None
    status: ActionStatus | None = None
    expected_updated_at: datetime

    @model_validator(mode="after")
    def strip_text(self):
        if self.action_text is not None:
            stripped = self.action_text.strip()
            self.action_text = stripped if stripped else None
        return self


def _table_exists(cur) -> bool:
    cur.execute("SELECT to_regclass('public.action_items') IS NOT NULL")
    return bool(cur.fetchone()[0])


def sync_action_items(read_conn, write_conn, today: date | None = None) -> dict:
    """Compute today's executive alerts FIRST, then sync inside ONE transaction.

    If alert calculation fails, no database rows are modified or cleared.
    Preserves user-entered owner_id, action_text, due_date and status across refreshes.
    """
    effective_date = today or date.today()
    summary = executive.compute_executive_summary(read_conn, effective_date)
    alerts = summary["management_alerts"]
    alert_map = {(a["proj_id"], a["code"]): a for a in alerts}

    created = 0
    updated_active = 0
    no_longer_raised = 0
    reopened = 0

    with write_conn.transaction():
        with write_conn.cursor() as cur:
            cur.execute(
                """
                SELECT action_id, proj_id, alert_code, status, is_active_alert, reopened_count
                FROM action_items
                FOR UPDATE
                """
            )
            existing = {
                (r[1], r[2]): {
                    "action_id": r[0],
                    "status": r[3],
                    "is_active_alert": bool(r[4]),
                    "reopened_count": r[5],
                }
                for r in cur.fetchall()
            }

            # Upsert / reopen active alerts
            for key, alert in alert_map.items():
                pid, code = key
                prev = existing.get(key)
                if prev is None:
                    cur.execute(
                        """
                        INSERT INTO action_items (
                            proj_id, alert_code, severity, reason, metric,
                            recommended_action, link_type, status, is_active_alert
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, 'Open', TRUE)
                        RETURNING action_id
                        """,
                        (
                            pid,
                            code,
                            alert["severity"],
                            alert["reason"],
                            alert["metric"],
                            alert["recommended_action"],
                            alert["link_type"],
                        ),
                    )
                    aid = cur.fetchone()[0]
                    cur.execute(
                        """
                        INSERT INTO action_item_history (action_id, changed_by, event_type, old_values, new_values)
                        VALUES (%s, NULL, 'created', NULL, %s::jsonb)
                        """,
                        (aid, json.dumps({"status": "Open", "is_active_alert": True, "severity": alert["severity"]})),
                    )
                    created += 1
                elif not prev["is_active_alert"]:
                    # Alert returned: keep old owner/action/due_date, reopen if Resolved, increment reopened_count
                    new_status = "Open" if prev["status"] == "Resolved" else prev["status"]
                    new_reopen = prev["reopened_count"] + 1
                    cur.execute(
                        """
                        UPDATE action_items
                        SET severity = %s, reason = %s, metric = %s,
                            recommended_action = %s, link_type = %s,
                            status = %s, is_active_alert = TRUE,
                            reopened_count = %s, cleared_at = NULL,
                            last_seen_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE action_id = %s
                        """,
                        (
                            alert["severity"],
                            alert["reason"],
                            alert["metric"],
                            alert["recommended_action"],
                            alert["link_type"],
                            new_status,
                            new_reopen,
                            prev["action_id"],
                        ),
                    )
                    cur.execute(
                        """
                        INSERT INTO action_item_history (action_id, changed_by, event_type, old_values, new_values)
                        VALUES (%s, NULL, 'alert_reopened', %s::jsonb, %s::jsonb)
                        """,
                        (
                            prev["action_id"],
                            json.dumps({"status": prev["status"], "is_active_alert": False, "reopened_count": prev["reopened_count"]}),
                            json.dumps({"status": new_status, "is_active_alert": True, "reopened_count": new_reopen}),
                        ),
                    )
                    reopened += 1
                else:
                    # Still active: update alert metadata ONLY; never overwrite user fields
                    cur.execute(
                        """
                        UPDATE action_items
                        SET severity = %s, reason = %s, metric = %s,
                            recommended_action = %s, link_type = %s,
                            last_seen_at = CURRENT_TIMESTAMP
                        WHERE action_id = %s
                        """,
                        (
                            alert["severity"],
                            alert["reason"],
                            alert["metric"],
                            alert["recommended_action"],
                            alert["link_type"],
                            prev["action_id"],
                        ),
                    )
                    updated_active += 1

            # Mark previously active alerts that are no longer raised (do NOT delete; do NOT say "fixed")
            for key, prev in existing.items():
                if key not in alert_map and prev["is_active_alert"]:
                    cur.execute(
                        """
                        UPDATE action_items
                        SET is_active_alert = FALSE,
                            cleared_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE action_id = %s
                        """,
                        (prev["action_id"],),
                    )
                    cur.execute(
                        """
                        INSERT INTO action_item_history (action_id, changed_by, event_type, old_values, new_values)
                        VALUES (%s, NULL, 'alert_no_longer_raised', %s::jsonb, %s::jsonb)
                        """,
                        (
                            prev["action_id"],
                            json.dumps({"is_active_alert": True}),
                            json.dumps({"is_active_alert": False}),
                        ),
                    )
                    no_longer_raised += 1

            cur.execute(
                """
                INSERT INTO action_sync_state (id, last_refreshed_at)
                VALUES (1, CURRENT_TIMESTAMP)
                ON CONFLICT (id) DO UPDATE SET last_refreshed_at = CURRENT_TIMESTAMP
                RETURNING last_refreshed_at
                """
            )
            last_refreshed_at = cur.fetchone()[0].isoformat()

    return {
        "last_refreshed_at": last_refreshed_at,
        "created": created,
        "updated_active": updated_active,
        "no_longer_raised": no_longer_raised,
        "reopened": reopened,
        "active_alert_count": len(alert_map),
    }


def _row_to_item(r: tuple) -> dict:
    return {
        "action_id": r[0],
        "proj_id": r[1],
        "proj_name": r[2],
        "alert_code": r[3],
        "severity": r[4],
        "reason": r[5],
        "metric": r[6],
        "recommended_action": r[7],
        "link_type": r[8],
        "owner_id": r[9],
        "owner_name": r[10],
        "owner_active": bool(r[11]) if r[9] is not None else None,
        "action_text": r[12],
        "due_date": r[13].isoformat() if r[13] else None,
        "status": r[14],
        "is_active_alert": bool(r[15]),
        "reopened_count": r[16],
        "first_seen_at": r[17].isoformat() if r[17] else None,
        "last_seen_at": r[18].isoformat() if r[18] else None,
        "cleared_at": r[19].isoformat() if r[19] else None,
        "updated_at": r[20].isoformat() if r[20] else None,
    }


def build_router(get_current_user: Callable, get_connection: Callable) -> APIRouter:
    router = APIRouter(prefix="/portfolio/actions", tags=["actions"])

    def require_management(current_user: dict = Depends(get_current_user)) -> dict:
        role = current_user.get("role")
        if role is None:
            conn = get_connection()
            try:
                conn.read_only = True
                with conn.cursor() as cur:
                    cur.execute("SELECT role FROM users WHERE id = %s", (current_user["id"],))
                    row = cur.fetchone()
                    role = row[0] if row else None
            finally:
                conn.close()
        if role not in portfolio_config.MANAGEMENT_ROLES:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return {**current_user, "role": role}

    @router.get("")
    def list_actions(
        status: str | None = Query(None),
        active_only: bool = Query(True),
        _user: dict = Depends(require_management),
    ):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                if not _table_exists(cur):
                    return {
                        "actions_available": False,
                        "last_refreshed_at": None,
                        "items": [],
                    }

                cur.execute("SELECT last_refreshed_at FROM action_sync_state WHERE id = 1")
                sync_row = cur.fetchone()
                last_refreshed_at = sync_row[0].isoformat() if sync_row else None

                clauses = []
                params = []
                if active_only:
                    clauses.append("a.is_active_alert = TRUE")
                if status:
                    clauses.append("a.status = %s")
                    params.append(status)
                where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

                cur.execute(
                    f"""
                    SELECT
                        a.action_id, a.proj_id, p.proj_name, a.alert_code, a.severity,
                        a.reason, a.metric, a.recommended_action, a.link_type,
                        a.owner_id, e.name, e.is_active,
                        a.action_text, a.due_date, a.status,
                        a.is_active_alert, a.reopened_count,
                        a.first_seen_at, a.last_seen_at, a.cleared_at, a.updated_at
                    FROM action_items a
                    JOIN project p ON p.proj_id = a.proj_id
                    LEFT JOIN employees e ON e.id = a.owner_id
                    {where_sql}
                    ORDER BY {SEVERITY_CASE_SQL}, a.due_date ASC NULLS LAST, a.proj_id, a.alert_code
                    """,
                    params,
                )
                rows = cur.fetchall()

            return {
                "actions_available": True,
                "last_refreshed_at": last_refreshed_at,
                "items": [_row_to_item(r) for r in rows],
            }
        finally:
            conn.close()

    @router.post("/sync")
    def trigger_sync(_user: dict = Depends(require_management)):
        read_conn = get_connection()
        write_conn = get_connection()
        try:
            with read_conn.cursor() as cur:
                if not _table_exists(cur):
                    raise HTTPException(status_code=503, detail="Action Centre schema not applied")
            # End read_conn's implicit transaction before compute_executive_summary sets read_only=True
            read_conn.rollback()
            return sync_action_items(read_conn, write_conn, today=date.today())
        finally:
            read_conn.close()
            write_conn.close()

    @router.put("/{action_id}")
    def update_action(
        action_id: int,
        payload: ActionUpdate,
        user: dict = Depends(require_management),
    ):
        sent = payload.model_dump(exclude_unset=True)
        sent.pop("expected_updated_at", None)
        if not sent:
            raise HTTPException(status_code=400, detail="No fields provided to update")

        conn = get_connection()
        try:
            with conn.transaction():
                with conn.cursor() as cur:
                    if not _table_exists(cur):
                        raise HTTPException(status_code=503, detail="Action Centre schema not applied")

                    cur.execute(
                        """
                        SELECT action_id, owner_id, action_text, due_date, status, updated_at
                        FROM action_items
                        WHERE action_id = %s
                        FOR UPDATE
                        """,
                        (action_id,),
                    )
                    existing = cur.fetchone()
                    if not existing:
                        raise HTTPException(status_code=404, detail="Action item not found")

                    current_updated_at = existing[5]
                    if current_updated_at != payload.expected_updated_at:
                        raise HTTPException(
                            status_code=409,
                            detail="This action item was updated by someone else. Refresh and try again.",
                        )

                    new_owner = sent["owner_id"] if "owner_id" in sent else existing[1]
                    # Only enforce active check when assigning a NEW owner; allow editing other fields if existing owner became inactive
                    if "owner_id" in sent and new_owner is not None and new_owner != existing[1]:
                        cur.execute("SELECT is_active FROM employees WHERE id = %s", (new_owner,))
                        emp = cur.fetchone()
                        if not emp or not emp[0]:
                            raise HTTPException(status_code=400, detail="New owner must be an active employee")

                    new_text = sent["action_text"] if "action_text" in sent else existing[2]
                    new_due = sent["due_date"] if "due_date" in sent else existing[3]
                    new_status = sent["status"] if "status" in sent else existing[4]

                    old_vals = {
                        "owner_id": existing[1],
                        "action_text": existing[2],
                        "due_date": existing[3].isoformat() if existing[3] else None,
                        "status": existing[4],
                    }
                    new_vals = {
                        "owner_id": new_owner,
                        "action_text": new_text,
                        "due_date": new_due.isoformat() if new_due else None,
                        "status": new_status,
                    }

                    cur.execute(
                        """
                        UPDATE action_items
                        SET owner_id = %s, action_text = %s, due_date = %s, status = %s,
                            updated_by = %s, updated_at = CURRENT_TIMESTAMP
                        WHERE action_id = %s
                        """,
                        (new_owner, new_text, new_due, new_status, user["id"], action_id),
                    )
                    cur.execute(
                        """
                        INSERT INTO action_item_history (action_id, changed_by, event_type, old_values, new_values)
                        VALUES (%s, %s, 'updated', %s::jsonb, %s::jsonb)
                        """,
                        (action_id, user["id"], json.dumps(old_vals), json.dumps(new_vals)),
                    )

                    cur.execute(
                        """
                        SELECT
                            a.action_id, a.proj_id, p.proj_name, a.alert_code, a.severity,
                            a.reason, a.metric, a.recommended_action, a.link_type,
                            a.owner_id, e.name, e.is_active,
                            a.action_text, a.due_date, a.status,
                            a.is_active_alert, a.reopened_count,
                            a.first_seen_at, a.last_seen_at, a.cleared_at, a.updated_at
                        FROM action_items a
                        JOIN project p ON p.proj_id = a.proj_id
                        LEFT JOIN employees e ON e.id = a.owner_id
                        WHERE a.action_id = %s
                        """,
                        (action_id,),
                    )
                    return _row_to_item(cur.fetchone())
        finally:
            conn.close()

    @router.get("/{action_id}/history")
    def get_history(action_id: int, _user: dict = Depends(require_management)):
        conn = get_connection()
        try:
            conn.read_only = True
            with conn.cursor() as cur:
                if not _table_exists(cur):
                    return {"actions_available": False, "history": [], "owner_names": {}}

                cur.execute("SELECT 1 FROM action_items WHERE action_id = %s", (action_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Action item not found")

                cur.execute(
                    """
                    SELECT h.history_id, h.event_type, h.changed_by, u.username,
                           h.old_values, h.new_values, h.changed_at
                    FROM action_item_history h
                    LEFT JOIN users u ON u.id = h.changed_by
                    WHERE h.action_id = %s
                    ORDER BY h.history_id DESC
                    """,
                    (action_id,),
                )
                rows = cur.fetchall()

                owner_ids: set[int] = set()
                for r in rows:
                    for vals in (r[4], r[5]):
                        if isinstance(vals, dict):
                            oid = vals.get("owner_id")
                            if isinstance(oid, int) and not isinstance(oid, bool):
                                owner_ids.add(oid)

                owner_names: dict[str, str] = {}
                if owner_ids:
                    cur.execute(
                        "SELECT id, name FROM employees WHERE id = ANY(%s)",
                        (sorted(owner_ids),),
                    )
                    for emp_id, emp_name in cur.fetchall():
                        if emp_name is not None:
                            owner_names[str(emp_id)] = emp_name

            return {
                "actions_available": True,
                "owner_names": owner_names,
                "history": [
                    {
                        "history_id": r[0],
                        "event_type": r[1],
                        "changed_by": r[2],
                        "changed_by_username": r[3],
                        "old_values": r[4],
                        "new_values": r[5],
                        "changed_at": r[6].isoformat() if r[6] else None,
                    }
                    for r in rows
                ],
            }
        finally:
            conn.close()

    return router
