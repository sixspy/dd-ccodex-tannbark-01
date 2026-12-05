"""实体级互斥，防止并发结批与重复扣面积。

tb_f01 起，争用键「浸灰投剂卡」（kind=lime_dose_card, ref_id=投剂卡 id）
也走本服务。每次请求的 holder 必须是唯一令牌（username#随机串），
不能只用工号——否则同一工号的两个并发请求会被当成同一持有者而双成。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone


class LockContended(PermissionError):
    """争用键已被另一个请求持有（浸灰投剂卡双成防护）。HTTP 层映射 409。"""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def acquire(conn: sqlite3.Connection, kind: str, ref_id: int, holder: str, ttl_sec: int = 900) -> None:
    kind = kind.strip()
    conn.execute(
        """
        INSERT INTO mutex_locks (kind, ref_id, holder, acquired_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(kind, ref_id) DO UPDATE SET
          holder=excluded.holder,
          acquired_at=excluded.acquired_at
        WHERE mutex_locks.holder = excluded.holder
        """,
        (kind, ref_id, holder, _now()),
    )
    row = conn.execute(
        "SELECT holder FROM mutex_locks WHERE kind=? AND ref_id=?",
        (kind, ref_id),
    ).fetchone()
    if row and row["holder"] != holder:
        raise LockContended(f"争用键 {kind}#{ref_id} 正被 {row['holder']} 持有")
    conn.commit()


def release(conn: sqlite3.Connection, kind: str, ref_id: int, holder: str) -> None:
    conn.execute(
        "DELETE FROM mutex_locks WHERE kind=? AND ref_id=? AND holder=?",
        (kind, ref_id, holder),
    )
    conn.commit()


def list_locks(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT id, kind, ref_id, holder, acquired_at FROM mutex_locks ORDER BY acquired_at DESC"
    ).fetchall()
    return [dict(r) for r in rows]