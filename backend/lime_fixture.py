"""tb_f01 / tannbark-01 事故夹具装载器。

夹具文件：``fixtures/tb_f01_lime_incident.json``
场景「浸灰未满却投鞣剂开鼓」（underclock）与争用场景（ready）。

本班独核：只创建 TB01-* 自有实体（专用槽/批/入池单/浸灰卡/投剂卡），
不修改种子里的工号口令（users）与库卷（leather_bins），也不借邻题
（浸酸/封存/发运）夹具代过。

时间锚定：
  - 测试做确定性断言时传 ``now=lime_fixture.FREEZE``，服务调用同传 FREEZE；
  - HTTP/脚本等真实钟面路径默认 ``now=None``（取当前 UTC），
    使「已浸 N 小时」与页面实时钟一致。
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backend import lime_flow, store

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "fixtures" / "tb_f01_lime_incident.json"

# 固定钟面：仅用于确定性服务级测试（夹具偏移相对它展开）
FREEZE = datetime(2026, 12, 5, 2, 0, 0, tzinfo=timezone.utc)

ACTOR: dict[str, Any] = {
    "id": 1,
    "username": "tanner",
    "display_name": "鞣制工",
    "role": "工段长",
}


def load_spec() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _resolve_now(now: datetime | str | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        parsed = lime_flow.parse_ts(now)
        return parsed or datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def materialize(conn, kind: str = "underclock", now: datetime | str | None = None) -> dict[str, Any]:
    """把指定场景落进给定连接（需已 bootstrap 建表+种子）。幂等。"""
    spec = load_spec()
    scenarios = spec.get("scenarios", {})
    if kind not in scenarios:
        raise KeyError(f"未知 tb_f01 夹具场景: {kind}")
    sc = scenarios[kind]
    lc = sc["lime_card"]
    dc = sc["dose_card"]
    now_dt = _resolve_now(now)

    existing = conn.execute(
        "SELECT id FROM lime_cards WHERE card_code=?", (lc["card_code"],)
    ).fetchone()
    if existing:
        card = lime_flow.get_lime_card(conn, card_code=lc["card_code"])
        dose = lime_flow.get_dose_card(conn, dose_card_code=dc["dose_card_code"])
        return {"scenario": sc, "lime_card": card, "dose_card": dose, "now": now_dt}

    # 1) 专用鞣槽（不动种子 tann_vats 行）
    conn.execute(
        """
        INSERT INTO tann_vats (vat_code, capacity_heads, status, bath_temp_c, note)
        VALUES (?, 80, '浸泡中', 22.0, ?)
        """,
        (lc["vat_code"], lc.get("vat_name", lc["vat_code"])),
    )
    vat_id = int(
        conn.execute("SELECT id FROM tann_vats WHERE vat_code=?", (lc["vat_code"],)).fetchone()[0]
    )

    # 2) 专用生皮批次（锁定态，满足入池前置）
    conn.execute(
        """
        INSERT INTO hide_lots
          (lot_code, species_id, supplier, head_count, gross_area_m2,
           remain_area_m2, grade_hint, status, locked, created_at)
        VALUES (?, 1, 'TB01夹具班', ?, 80.0, 80.0, 'A', '已入池', 1, ?)
        """,
        (lc["lot_code"], int(dc["head_in"]), now_dt.isoformat()),
    )
    lot_id = int(
        conn.execute("SELECT id FROM hide_lots WHERE lot_code=?", (lc["lot_code"],)).fetchone()[0]
    )

    # 3) 入池单（浸灰作业所在池/槽），起算戳与浸灰钟一致
    started_dt = now_dt - timedelta(hours=float(lc["started_offset_hours"]))
    conn.execute(
        """
        INSERT INTO pool_entries
          (entry_code, lot_id, vat_id, soak_hours, operator, status, entered_at, note)
        VALUES (?, ?, ?, ?, ?, '浸泡中', ?, ?)
        """,
        (
            lc["entry_code"],
            lot_id,
            vat_id,
            float(lc["required_hours"]),
            lc.get("operator", ACTOR["display_name"]),
            started_dt.isoformat(),
            lc.get("note", ""),
        ),
    )
    pool_id = int(
        conn.execute(
            "SELECT id FROM pool_entries WHERE entry_code=?", (lc["entry_code"],)
        ).fetchone()[0]
    )
    conn.commit()

    # 4) 浸灰卡（权威浸灰钟）
    card = lime_flow.open_lime_card(
        conn,
        ACTOR,
        card_code=lc["card_code"],
        pool_id=pool_id,
        required_hours=float(lc["required_hours"]),
        started_at=started_dt.isoformat(),
        note=lc.get("note", ""),
        now=now_dt,
    )

    # 5) 浸灰投剂卡（争用键实体，待投剂）；配方优先用夹具点名的封存配方
    recipe = conn.execute(
        "SELECT id FROM liquor_recipes WHERE recipe_code=?", (dc["recipe_code"],)
    ).fetchone()
    recipe_id = int(recipe["id"]) if recipe else 1
    dose = lime_flow.create_dose_card(
        conn,
        ACTOR,
        dose_card_code=dc["dose_card_code"],
        lime_card_id=int(card["id"]),
        batch_code=dc["batch_code"],
        recipe_id=recipe_id,
        head_in=int(dc["head_in"]),
        agent_code=dc.get("agent_code", "QT"),
        agent_name=dc.get("agent_name", ""),
        dose_pct=float(dc.get("dose_pct", 0.0)),
        note=dc.get("note", ""),
    )
    return {"scenario": sc, "lime_card": card, "dose_card": dose, "now": now_dt}


def main() -> None:
    parser = argparse.ArgumentParser(description="装载 tb_f01 浸灰事故夹具")
    parser.add_argument("--kind", default="underclock", choices=["underclock", "ready"])
    parser.add_argument("--db", default=None, help="覆盖 TANNBARK_DB 路径")
    args = parser.parse_args()
    if args.db:
        os.environ["TANNBARK_DB"] = args.db
    conn = store.bootstrap()
    try:
        out = materialize(conn, kind=args.kind)
        print(
            f"[tb_f01] 夹具 {args.kind} 已装载："
            f"lime={out['lime_card']['card_code']} "
            f"dose={out['dose_card']['dose_card_code']} "
            f"now={out['now'].isoformat()}"
        )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
