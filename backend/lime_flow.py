"""浸灰计时服务（tb_f01 / 编号 tannbark-01）。

==========================================================================
取舍段 · 落库正确性口径（择一写死，禁止两路并用）
==========================================================================
本题只采用【甲路径 A】，常量见 ``policy.LIME_CLOCK_GATE_PATH == "A"``：

    浸灰钟点核验  ┐
                  ├─ 捆进同一个 SQLite 事务
    正式开鼓投剂写入 ┘（tan_batches 正式开鼓行 + lime_dose_cards 升正
                      投剂戳 + lime_cards 状态 + tann_vats 状态）

钟点未满时在任何正式写入之前抛出 ``policy.RuleError``；若写入中途失败，
``tan_batch_flow.open_batch`` 回滚整个事务，正式区不增任何行
（测试 tb_f01_lime_clock 对计数与回滚边界逐项断言）。

【乙路径 B】（先写影子投剂匣、正式开鼓栏升正前保持原样、随后服务端
原子迁入）明确不采用：本模块不设 shadow 表、不设迁入任务，测试反向钉死。

``lime_dose_cards``（浸灰投剂卡）是争用键「浸灰投剂卡」的作业凭证与
争用实体，不是乙路径的影子匣：它在投剂前以「待投剂」立卡，升正与正式
开鼓行在同一事务内原子完成。

两端闸口（联改，缺一不可）：
  1. 本服务 ``evaluate_gate`` / ``assert`` 口径 —— 浸灰计时服务端闸；
  2. ``tan_batch_flow.open_batch`` 在写正式开鼓行前调用本服务闸 ——
     鞣制开鼓服务端闸（legacy ``POST /api/tan/batches`` 同受约束）。

「浸灰钟与投剂戳须同窗」：一次开鼓使用同一个窗口时刻 ``window``，
钟点快照 ``clock_at`` 与投剂戳 ``dose_at`` 写入同一 ISO 时间戳。
==========================================================================
"""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from backend import identity, mutex, policy

CORRECTNESS_PATH = policy.LIME_CLOCK_GATE_PATH  # 固定 "A"
CONTENTION_KEY = policy.LIME_DOSE_CARD_CONTENTION_KEY  # "浸灰投剂卡"
LOCK_KIND = policy.LIME_DOSE_CARD_LOCK_KIND  # "lime_dose_card"


# ---------------------------------------------------------------------------
# 时钟：唯一钟面与同窗快照
# ---------------------------------------------------------------------------

def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def parse_ts(value: str | None) -> datetime | None:
    """解析库内 ISO 时间戳（兼容结尾 Z）；无法解析返回 None。"""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def clock_snapshot(card: sqlite3.Row | dict, now: datetime | None = None) -> dict[str, Any]:
    """按浸灰卡起算戳计算钟点快照。``now`` 可注入以做确定性测试。"""
    required = float(card["required_hours"])
    started = parse_ts(card["started_at"]) or _now_dt()
    window = now or _now_dt()
    if window.tzinfo is None:
        window = window.replace(tzinfo=timezone.utc)
    elapsed = max(0.0, (window - started).total_seconds() / 3600.0)
    full = elapsed + policy.LIME_CLOCK_EPS_HOURS >= required
    remaining = max(0.0, required - elapsed)
    return {
        "required_hours": round(required, 4),
        "elapsed_hours": round(elapsed, 4),
        "remaining_hours": round(remaining, 4),
        "full": bool(full),
        "window_at": _iso(window),
    }


def assert_clock_full(snap: dict[str, Any]) -> None:
    """浸灰计时服务闸：未满即拒，文案统一含「浸灰钟点未满」。"""
    if policy.LIME_CLOCK_MUST_FULL_BEFORE_DRUM and not snap["full"]:
        raise policy.RuleError(
            policy.lime_clock_shortfall_message(
                float(snap["elapsed_hours"]),
                float(snap["required_hours"]),
                float(snap["remaining_hours"]),
            )
        )


# ---------------------------------------------------------------------------
# 浸灰卡（浸灰钟）
# ---------------------------------------------------------------------------

def get_lime_card(
    conn: sqlite3.Connection,
    *,
    card_id: int | None = None,
    card_code: str | None = None,
) -> dict:
    if card_id is not None:
        row = conn.execute("SELECT * FROM lime_cards WHERE id=?", (card_id,)).fetchone()
    elif card_code:
        row = conn.execute("SELECT * FROM lime_cards WHERE card_code=?", (card_code,)).fetchone()
    else:
        raise policy.RuleError("缺少浸灰卡标识")
    if not row:
        raise policy.RuleError("浸灰卡不存在")
    return dict(row)


def open_lime_card(
    conn: sqlite3.Connection,
    user: dict,
    *,
    card_code: str,
    pool_id: int,
    required_hours: float = policy.LIME_CLOCK_REQUIRED_DEFAULT_HOURS,
    started_at: str | None = None,
    started_offset_hours: float | None = None,
    note: str = "",
    now: datetime | None = None,
) -> dict:
    """开一张浸灰卡（起算浸灰钟）。"""
    card_code = policy.require_text(card_code, "浸灰卡编号")
    required_hours = policy.require_positive(required_hours, "规定浸灰钟点")
    pool = conn.execute("SELECT * FROM pool_entries WHERE id=?", (pool_id,)).fetchone()
    if not pool:
        raise policy.RuleError("入池记录不存在，无法开浸灰钟")
    if conn.execute(
        "SELECT 1 FROM lime_cards WHERE card_code=?", (card_code,)
    ).fetchone():
        raise policy.RuleError("浸灰卡编号已存在")

    window = now or _now_dt()
    if started_at:
        start_dt = parse_ts(started_at) or window
    elif started_offset_hours is not None:
        start_dt = window - timedelta(hours=float(started_offset_hours))
    else:
        start_dt = window

    cur = conn.execute(
        """
        INSERT INTO lime_cards
          (card_code, pool_id, vat_id, lot_id, required_hours, started_at,
           clock_source, status, operator, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 'server', '浸灰中', ?, ?, ?)
        """,
        (
            card_code,
            int(pool["id"]),
            int(pool["vat_id"]),
            pool["lot_id"],
            required_hours,
            _iso(start_dt),
            user["display_name"],
            note or "",
            _iso(window),
        ),
    )
    conn.commit()
    identity.audit(conn, user["username"], "开浸灰钟", card_code)
    return get_lime_card(conn, card_id=int(cur.lastrowid))


def list_lime_cards(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT c.*, p.entry_code, v.vat_code, l.lot_code
        FROM lime_cards c
        JOIN pool_entries p ON p.id = c.pool_id
        JOIN tann_vats v ON v.id = c.vat_id
        LEFT JOIN hide_lots l ON l.id = c.lot_id
        ORDER BY c.id DESC
        """
    ).fetchall()
    items: list[dict] = []
    for row in rows:
        item = dict(row)
        snap = clock_snapshot(item)
        item["elapsed_hours"] = snap["elapsed_hours"]
        item["remaining_hours"] = snap["remaining_hours"]
        item["clock_full"] = snap["full"]
        item["window_at"] = snap["window_at"]
        items.append(item)
    return items


# ---------------------------------------------------------------------------
# 浸灰投剂卡（争用键实体）
# ---------------------------------------------------------------------------

def get_dose_card(
    conn: sqlite3.Connection,
    *,
    dose_card_id: int | None = None,
    dose_card_code: str | None = None,
) -> dict:
    if dose_card_id is not None:
        row = conn.execute(
            "SELECT * FROM lime_dose_cards WHERE id=?", (dose_card_id,)
        ).fetchone()
    elif dose_card_code:
        row = conn.execute(
            "SELECT * FROM lime_dose_cards WHERE dose_card_code=?", (dose_card_code,)
        ).fetchone()
    else:
        raise policy.RuleError("缺少浸灰投剂卡标识")
    if not row:
        raise policy.RuleError("浸灰投剂卡不存在")
    return dict(row)


def create_dose_card(
    conn: sqlite3.Connection,
    user: dict,
    *,
    dose_card_code: str,
    lime_card_id: int,
    batch_code: str,
    recipe_id: int,
    head_in: int,
    agent_code: str = "QT",
    agent_name: str = "",
    dose_pct: float = 0.0,
    note: str = "",
) -> dict:
    """登记一张浸灰投剂卡（待投剂）。此步不写正式开鼓区。"""
    dose_card_code = policy.require_text(dose_card_code, "浸灰投剂卡编号")
    batch_code = policy.require_text(batch_code, "正式开鼓场次号")
    head_in = int(policy.require_positive(head_in, "投剂开鼓头数"))
    dose_pct = float(policy.require_non_negative(dose_pct, "鞣剂比例"))
    lime_card = get_lime_card(conn, card_id=int(lime_card_id))
    recipe = conn.execute(
        "SELECT * FROM liquor_recipes WHERE id=?", (recipe_id,)
    ).fetchone()
    if not recipe:
        raise policy.RuleError("鞣液配方不存在")
    vat = conn.execute(
        "SELECT * FROM tann_vats WHERE id=?", (lime_card["vat_id"],)
    ).fetchone()
    if head_in > int(vat["capacity_heads"]):
        raise policy.RuleError("投剂开鼓头数超过鞣槽容量")
    if conn.execute(
        "SELECT 1 FROM lime_dose_cards WHERE dose_card_code=?", (dose_card_code,)
    ).fetchone():
        raise policy.RuleError("浸灰投剂卡编号已存在")
    if conn.execute(
        "SELECT 1 FROM lime_dose_cards WHERE lime_card_id=?", (lime_card["id"],)
    ).fetchone():
        raise policy.RuleError("该浸灰卡已登记投剂卡")
    if conn.execute(
        "SELECT 1 FROM tan_batches WHERE batch_code=?", (batch_code,)
    ).fetchone():
        raise policy.RuleError("鞣制场次号重复")

    snap = clock_snapshot(lime_card)
    cur = conn.execute(
        """
        INSERT INTO lime_dose_cards
          (dose_card_code, lime_card_id, vat_id, batch_code, recipe_id, head_in,
           agent_code, agent_name, dose_pct, required_hours, elapsed_hours,
           clock_at, dose_at, status, holder, operator, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', '待投剂', '', ?, ?, ?)
        """,
        (
            dose_card_code,
            int(lime_card["id"]),
            int(lime_card["vat_id"]),
            batch_code,
            int(recipe_id),
            head_in,
            agent_code or "",
            agent_name or "",
            dose_pct,
            float(lime_card["required_hours"]),
            snap["elapsed_hours"],
            user["display_name"],
            note or "",
            _iso(_now_dt()),
        ),
    )
    conn.commit()
    identity.audit(conn, user["username"], "登记浸灰投剂卡", dose_card_code)
    return get_dose_card(conn, dose_card_id=int(cur.lastrowid))


def dose_readiness(
    conn: sqlite3.Connection, dose: dict, now: datetime | None = None
) -> dict[str, Any]:
    """页面/接口共用的权威闸口状态（鞣槽页假绿必须只认这里的 can_dose）。"""
    card = get_lime_card(conn, card_id=int(dose["lime_card_id"]))
    snap = clock_snapshot(card, now=now)
    status = dose["status"]
    if status == "已投剂开鼓":
        can_dose = False
        status_text = "已投剂开鼓"
        reason = (
            f"浸灰投剂卡 {dose['dose_card_code']} 已投剂开鼓"
            f"（正式场次 {dose['batch_code']}），禁止重复开鼓"
        )
    elif status != "待投剂":
        can_dose = False
        status_text = status
        reason = f"浸灰投剂卡状态为 {status}，不可投剂开鼓"
    elif not snap["full"]:
        can_dose = False
        status_text = "浸灰未满·禁投"
        reason = policy.lime_clock_shortfall_message(
            snap["elapsed_hours"], snap["required_hours"], snap["remaining_hours"]
        )
    else:
        can_dose = True
        status_text = "钟满·可投"
        reason = (
            f"浸灰钟点已满（{snap['elapsed_hours']:.2f}/{snap['required_hours']:.1f}h），"
            "核验通过，可投鞣剂开鼓"
        )
    return {
        "dose_card_id": int(dose["id"]),
        "dose_card_code": dose["dose_card_code"],
        "lime_card_id": int(card["id"]),
        "lime_card_code": card["card_code"],
        "vat_id": int(dose["vat_id"]),
        "batch_code": dose["batch_code"],
        "status": status,
        "status_text": status_text,
        "clock_full": snap["full"],
        "can_dose": bool(can_dose),
        "required_hours": snap["required_hours"],
        "elapsed_hours": snap["elapsed_hours"],
        "remaining_hours": snap["remaining_hours"],
        "window_at": snap["window_at"],
        "reason": reason,
        "contention_key": CONTENTION_KEY,
    }


def list_dose_cards(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT d.*, c.card_code AS lime_card_code, c.started_at AS lime_started_at,
               c.required_hours AS lime_required_hours,
               p.entry_code, v.vat_code, r.recipe_code
        FROM lime_dose_cards d
        JOIN lime_cards c ON c.id = d.lime_card_id
        JOIN pool_entries p ON p.id = c.pool_id
        JOIN tann_vats v ON v.id = d.vat_id
        JOIN liquor_recipes r ON r.id = d.recipe_id
        ORDER BY d.id DESC
        """
    ).fetchall()
    items: list[dict] = []
    for row in rows:
        item = dict(row)
        readiness = dose_readiness(conn, item)
        for key in (
            "status_text", "clock_full", "can_dose", "required_hours",
            "elapsed_hours", "remaining_hours", "window_at", "reason",
            "contention_key",
        ):
            item[key] = readiness[key]
        items.append(item)
    return items


def readiness_by_code(conn: sqlite3.Connection, dose_card_code: str) -> dict[str, Any]:
    dose = get_dose_card(conn, dose_card_code=dose_card_code)
    return dose_readiness(conn, dose)


def overview(conn: sqlite3.Connection) -> dict[str, Any]:
    """总览页只读看板数据：只示警/核钟，绝不提供代签开鼓能力。"""
    cards = list_lime_cards(conn)
    dose_cards = list_dose_cards(conn)
    return {
        "proxy_signoff": False,
        "correctness_path": CORRECTNESS_PATH,
        "contention_key": CONTENTION_KEY,
        "cards": cards,
        "dose_cards": dose_cards,
        "counts": {
            "lime_cards": len(cards),
            "clock_full": sum(1 for c in cards if c["clock_full"]),
            "clock_under": sum(1 for c in cards if not c["clock_full"]),
            "dose_cards": len(dose_cards),
            "dose_started": sum(1 for d in dose_cards if d["status"] == "已投剂开鼓"),
            "dose_blocked_underclock": sum(
                1 for d in dose_cards if d["status"] == "待投剂" and not d["clock_full"]
            ),
        },
    }


# ---------------------------------------------------------------------------
# 闸口汇聚与甲路径正式开鼓
# ---------------------------------------------------------------------------

def evaluate_gate(
    conn: sqlite3.Connection,
    *,
    lime_card_id: int | None = None,
    dose_card_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """鞣制开鼓服务在写正式行前调用的统一闸口（第二端）。

    返回同窗快照；钟点未满或投剂卡已处理即抛 RuleError。
    """
    dose: dict | None = None
    if dose_card_id is not None:
        dose = get_dose_card(conn, dose_card_id=int(dose_card_id))
        lime_id = int(dose["lime_card_id"])
    elif lime_card_id is not None:
        lime_id = int(lime_card_id)
    else:
        raise policy.RuleError("缺少浸灰卡/浸灰投剂卡上下文，无法核验浸灰钟点")

    lime = get_lime_card(conn, card_id=lime_id)
    window = now or _now_dt()
    snap = clock_snapshot(lime, now=window)
    assert_clock_full(snap)  # 闸口一：浸灰计时服务权威核验
    if dose is not None and dose["status"] != "待投剂":
        raise policy.RuleError(
            f"浸灰投剂卡 {dose['dose_card_code']} 状态为「{dose['status']}」，禁止重复开鼓"
        )
    return {"lime": lime, "dose": dose, "snap": snap, "window_iso": snap["window_at"]}


def complete_dose_in_tx(
    conn: sqlite3.Connection,
    *,
    dose_id: int,
    lime_card_id: int,
    batch_id: int,
    snap: dict[str, Any],
    operator: str = "",
) -> None:
    """在开鼓事务内把投剂卡升正并写入同窗戳（不得自行 commit）。

    CAS 条件 ``status='待投剂'`` 是争用之外的第二道落库防线；
    影响行数不为 1 即抛错，由开鼓事务整体回滚。
    """
    cur = conn.execute(
        """
        UPDATE lime_dose_cards
        SET status='已投剂开鼓',
            batch_id=?,
            clock_at=?,
            dose_at=?,
            elapsed_hours=?,
            holder=?,
            operator=?
        WHERE id=? AND status='待投剂'
        """,
        (
            int(batch_id),
            snap["window_at"],
            snap["window_at"],
            float(snap["elapsed_hours"]),
            operator or "",
            operator or "",
            int(dose_id),
        ),
    )
    if cur.rowcount != 1:
        raise policy.RuleError("浸灰投剂卡升正失败：卡片状态已变化，事务回滚")
    conn.execute(
        "UPDATE lime_cards SET status='已投剂开鼓' WHERE id=? AND status='浸灰中'",
        (int(lime_card_id),),
    )


def start_dose_card(
    conn: sqlite3.Connection,
    user: dict,
    dose_card_code: str,
    *,
    now: datetime | None = None,
    holder_token: str | None = None,
) -> dict[str, Any]:
    """甲路径用例：核验浸灰钟 + 争用加锁 + 同事务正式开鼓投剂。

    成功返回 ``{batch, dose_card, lime_card, clock}``；
    钟点未满抛 ``policy.RuleError``（正式区零增行）；
    并发双成时败者抛 ``mutex.LockContended``（HTTP 409）。
    """
    dose0 = get_dose_card(conn, dose_card_code=dose_card_code)
    window = now or _now_dt()

    # 无锁快检：未满直接拒绝，不进入争用段
    lime0 = get_lime_card(conn, card_id=int(dose0["lime_card_id"]))
    snap0 = clock_snapshot(lime0, now=window)
    assert_clock_full(snap0)

    # 争用段另起：键「浸灰投剂卡」，按投剂卡实体加锁；holder 用请求级唯一令牌
    holder = holder_token or f"{user['username']}#{secrets.token_hex(8)}"
    try:
        mutex.acquire(conn, LOCK_KIND, int(dose0["id"]), holder)
    except mutex.LockContended as exc:
        # 不在共享连接上 rollback：失败的 upsert 无写入；回滚可能殃及同连接
        # 并发胜者的未提交事务。服务级独立连接场景由连接关闭兜底回滚。
        raise mutex.LockContended(
            f"{CONTENTION_KEY}争用失败（{dose_card_code}）：{exc}"
        ) from exc

    try:
        # 闸口二落地：统一走鞣制开鼓服务，正式开鼓行与投剂戳在同一事务提交
        from backend import tan_batch_flow

        batch = tan_batch_flow.open_batch(
            conn,
            user,
            batch_code=dose0["batch_code"],
            vat_id=int(dose0["vat_id"]),
            recipe_id=int(dose0["recipe_id"]),
            pool_id=None,
            head_in=int(dose0["head_in"]),
            note=dose0["note"] or f"浸灰投剂卡 {dose_card_code}",
            lime_card_id=int(dose0["lime_card_id"]),
            dose_card_id=int(dose0["id"]),
            dose_agent_code=dose0["agent_code"],
            dose_agent_name=dose0["agent_name"],
            dose_pct=float(dose0["dose_pct"]),
            clock_now=window,
            lock_holder=holder,
        )
    finally:
        mutex.release(conn, LOCK_KIND, int(dose0["id"]), holder)

    dose = get_dose_card(conn, dose_card_code=dose_card_code)
    lime = get_lime_card(conn, card_id=int(dose["lime_card_id"]))
    snap = clock_snapshot(lime, now=window)
    return {"batch": batch, "dose_card": dose, "lime_card": lime, "clock": snap}
