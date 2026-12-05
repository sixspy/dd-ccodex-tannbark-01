"""tb_f01_lime_clock —— 甲面：浸灰钟点门禁与落库边界（编号 tannbark-01）。

事故夹具：fixtures/tb_f01_lime_incident.json 场景「浸灰未满却投鞣剂开鼓」。
本文件只用本班自己的夹具与实体（LIME-TB01-* / LDOSE-TB01-* / TAN-TB01-*），
不借邻题（浸酸/封存/发运）夹具代过。

正确性口径（取舍段写死，择甲、不混乙）：
  【甲路径】浸灰钟点核验与正式开鼓投剂写入捆进同一数据库事务；
           钟点未满 -> 业务拒绝并回滚，正式区（tan_batches 正式开鼓行、
           lime_dose_cards 升正戳）不增行。
  【乙路径】影子投剂匣 + 正式栏原样 + 服务端原子迁入 —— 本题不采用，
           本文件对其存在性做反向钉死。

题面断言对应：「失败测甲断言钟点未满仍增正式开鼓行」——
即把事故现象（未满钟点本不该增的正式开鼓行被增了）钉成永久红线：
修复后任何未满钟点的投剂开鼓都必须被拒且正式区零增行。
"""
from __future__ import annotations

import json
from datetime import timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
from app import app
from backend import lime_flow, lime_fixture, policy, store, tan_batch_flow

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = ROOT / "fixtures" / "tb_f01_lime_incident.json"

USER = {"id": 1, "username": "tanner", "display_name": "鞣制工", "role": "工段长"}
FREEZE = lime_fixture.FREEZE  # 2026-12-05T02:00:00+00:00，夹具相对偏移的固定钟面


# ---------------------------------------------------------------------------
# 夹具与连接
# ---------------------------------------------------------------------------

@pytest.fixture()
def conn_under(tmp_path):
    c = store.connect(tmp_path / "tb_f01_clock_under.db")
    store.bootstrap(c)
    lime_fixture.materialize(c, kind="underclock", now=FREEZE)
    yield c
    c.close()


@pytest.fixture()
def conn_ready(tmp_path):
    c = store.connect(tmp_path / "tb_f01_clock_ready.db")
    store.bootstrap(c)
    lime_fixture.materialize(c, kind="ready", now=FREEZE)
    yield c
    c.close()


@pytest.fixture()
def client_under(conn_under, tmp_path, monkeypatch):
    """HTTP 层：app 全局连接指到本班事故库供鉴权/只读路由；
    投剂开鼓路由按 TANNBARK_DB 开 per-request 连接，故把环境指到同一库文件。"""
    monkeypatch.setenv("TANNBARK_DB", str(tmp_path / "tb_f01_clock_under.db"))
    app_module._conn = conn_under
    with TestClient(app) as client:
        yield client
    app_module._conn = None


def _token(client: TestClient) -> dict:
    r = client.post("/api/login", json={"username": "tanner", "password": "bark-demo"})
    assert r.status_code == 200, r.text
    return {"X-Token": r.json()["token"]}


def _count(conn, table: str, where: str = "", args=()) -> int:
    return int(
        conn.execute(f"SELECT COUNT(*) FROM {table} {where}", args).fetchone()[0]
    )


# ---------------------------------------------------------------------------
# 0. 夹具本身就是题面点名的事故，且口径写死为甲
# ---------------------------------------------------------------------------

def test_named_incident_fixture_and_path_a_are_fixed():
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert raw["task_id"] == "tannbark-01"
    assert raw["fixture_code"] == "TB_F01_LIME_UNDERCLOCK_DOSE"
    assert raw["scenario_name"] == "浸灰未满却投鞣剂开鼓"
    assert raw["correctness_path"] == "A"
    assert raw["contention_key"] == "浸灰投剂卡"
    # 口径必须在策略层与计时服务层同时写死，且不得出现乙路径开关
    assert policy.LIME_CLOCK_GATE_PATH == "A"
    assert lime_flow.CORRECTNESS_PATH == "A"
    assert lime_flow.CONTENTION_KEY == "浸灰投剂卡"
    assert not hasattr(lime_flow, "migrate_shadow_dose")
    assert not hasattr(lime_flow, "shadow_dose")


def test_no_path_b_shadow_tables_exist(conn_under):
    names = {
        r[0]
        for r in conn_under.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert "lime_shadow_dose" not in names
    assert "lime_dose_shadow_box" not in names
    # 甲路径的正式区表必须存在且可断言
    assert "lime_cards" in names
    assert "lime_dose_cards" in names


# ---------------------------------------------------------------------------
# 1. 事故复现口径：夹具钟点确实未满
# ---------------------------------------------------------------------------

def test_incident_card_clock_is_underfull(conn_under):
    card = lime_flow.get_lime_card(conn_under, card_code="LIME-TB01-JIA")
    snap = lime_flow.clock_snapshot(card, now=FREEZE)
    assert snap["required_hours"] == pytest.approx(24.0)
    assert snap["elapsed_hours"] == pytest.approx(3.0, abs=0.01)
    assert snap["remaining_hours"] == pytest.approx(21.0, abs=0.01)
    assert snap["full"] is False
    readiness = lime_flow.dose_readiness(
        conn_under,
        lime_flow.get_dose_card(conn_under, dose_card_code="LDOSE-TB01-JIA"),
        now=FREEZE,
    )
    assert readiness["can_dose"] is False
    assert "浸灰钟点未满" in readiness["reason"]


# ---------------------------------------------------------------------------
# 2. 失败测甲（核心红线）：钟点未满仍增正式开鼓行 —— 修复后必须零增行
# ---------------------------------------------------------------------------

def test_underclock_dose_start_rejected_and_formal_area_has_no_new_row(conn_under):
    before_batches = _count(conn_under, "tan_batches")
    before_formal_dose = _count(
        conn_under, "lime_dose_cards", "WHERE status='已投剂开鼓'"
    )
    before_lime_done = _count(
        conn_under, "lime_cards", "WHERE status='已投剂开鼓'"
    )

    with pytest.raises(policy.RuleError) as exc:
        lime_flow.start_dose_card(conn_under, USER, "LDOSE-TB01-JIA", now=FREEZE)
    assert "浸灰钟点未满" in str(exc.value)

    # 落库边界可断言：正式开鼓行不增
    assert _count(conn_under, "tan_batches") == before_batches
    assert _count(
        conn_under, "tan_batches", "WHERE batch_code=?", ("TAN-TB01-ILLEGAL",)
    ) == 0
    # 投剂卡保持原样（待投剂，未升正、无 batch_id、无投剂戳）
    dose = lime_flow.get_dose_card(conn_under, dose_card_code="LDOSE-TB01-JIA")
    assert dose["status"] == "待投剂"
    assert dose["batch_id"] is None
    assert dose["dose_at"] == ""
    assert _count(
        conn_under, "lime_dose_cards", "WHERE status='已投剂开鼓'"
    ) == before_formal_dose
    assert _count(conn_under, "lime_cards", "WHERE status='已投剂开鼓'") == before_lime_done
    # 未满拒绝发生在争用加锁之前/或锁已释放：不得残留争用锁
    assert _count(
        conn_under, "mutex_locks", "WHERE kind=?", (lime_flow.LOCK_KIND,)
    ) == 0


def test_underclock_via_http_returns_400_and_no_row(client_under):
    h = _token(client_under)
    r = client_under.post(
        "/api/lime/dose-cards/LDOSE-TB01-JIA/start", headers=h
    )
    assert r.status_code == 400, r.text
    assert "浸灰钟点未满" in r.json()["error"]
    # 直接查库断言边界（HTTP 失败响应后正式区零增行）
    conn = app_module._conn
    assert _count(conn, "tan_batches", "WHERE batch_code=?", ("TAN-TB01-ILLEGAL",)) == 0


# ---------------------------------------------------------------------------
# 3. 甲路径事务边界：写入中途失败必须整体回滚，正式区不增行
# ---------------------------------------------------------------------------

def test_path_a_midwrite_failure_rolls_back_formal_rows(conn_ready, monkeypatch):
    # 钟点已满，能越过钟闸；在「正式开鼓行插入之后、投剂卡升正写入」处注入故障
    def _boom(*_args, **_kwargs):
        raise RuntimeError("注入故障：正式写入中途失败")

    monkeypatch.setattr(lime_flow, "complete_dose_in_tx", _boom)

    with pytest.raises(RuntimeError, match="注入故障"):
        lime_flow.start_dose_card(conn_ready, USER, "LDOSE-TB01-READY", now=FREEZE)

    # 事务回滚后：tan_batches 没有正式开鼓行，投剂卡仍待投剂
    assert _count(
        conn_ready, "tan_batches", "WHERE batch_code=?", ("TAN-TB01-READY",)
    ) == 0
    dose = lime_flow.get_dose_card(conn_ready, dose_card_code="LDOSE-TB01-READY")
    assert dose["status"] == "待投剂"
    assert dose["batch_id"] is None
    assert _count(
        conn_ready, "lime_dose_cards", "WHERE status='已投剂开鼓'"
    ) == 0


# ---------------------------------------------------------------------------
# 4. 正向：钟满时甲路径同事务落正式行，浸灰钟与投剂戳同窗
# ---------------------------------------------------------------------------

def test_full_clock_path_a_commits_formal_row_with_same_window_stamp(conn_ready):
    out = lime_flow.start_dose_card(
        conn_ready, USER, "LDOSE-TB01-READY", now=FREEZE
    )
    batch = out["batch"]
    dose = out["dose_card"]
    snap = out["clock"]

    assert batch["batch_code"] == "TAN-TB01-READY"
    assert batch["status"] == "鞣制中"
    assert batch["lime_card_id"] == out["lime_card"]["id"]
    assert dose["status"] == "已投剂开鼓"
    assert dose["batch_id"] == batch["id"]
    # 浸灰钟核验时刻与投剂戳必须同窗（同一窗口时间戳）
    assert snap["window_at"] == FREEZE.isoformat()
    assert dose["clock_at"] == dose["dose_at"] == FREEZE.isoformat()
    assert dose["elapsed_hours"] == pytest.approx(3.0, abs=0.01)
    assert dose["required_hours"] == pytest.approx(2.0)
    lime_card = lime_flow.get_lime_card(conn_ready, card_code="LIME-TB01-READY")
    assert lime_card["status"] == "已投剂开鼓"
    # 鞣槽同步进入鞣制中
    vat = conn_ready.execute(
        "SELECT status FROM tann_vats WHERE id=?", (dose["vat_id"],)
    ).fetchone()
    assert vat["status"] == "鞣制中"
    # 重复升正被拒，不得双成
    with pytest.raises(policy.RuleError):
        lime_flow.start_dose_card(conn_ready, USER, "LDOSE-TB01-READY", now=FREEZE)
    assert _count(
        conn_ready, "tan_batches", "WHERE batch_code=?", ("TAN-TB01-READY",)
    ) == 1


# ---------------------------------------------------------------------------
# 5. 联改两端闸口：鞣制开鼓服务自身也必须拦未满浸灰钟（不只靠新端点）
# ---------------------------------------------------------------------------

def test_tan_drum_service_own_gate_blocks_underclock_lime(conn_under):
    card = lime_flow.get_lime_card(conn_under, card_code="LIME-TB01-JIA")
    with pytest.raises(policy.RuleError, match="浸灰钟点未满"):
        tan_batch_flow.open_batch(
            conn_under,
            USER,
            batch_code="TAN-DIRECT-BLOCKED",
            vat_id=int(card["vat_id"]),
            recipe_id=1,
            pool_id=None,
            head_in=10,
            lime_card_id=int(card["id"]),
            clock_now=FREEZE,
        )
    assert _count(
        conn_under, "tan_batches", "WHERE batch_code=?", ("TAN-DIRECT-BLOCKED",)
    ) == 0


def test_legacy_tan_batch_http_route_enforces_lime_gate(client_under):
    h = _token(client_under)
    card = client_under.get("/api/lime/cards", headers=h).json()["items"]
    jia = next(c for c in card if c["card_code"] == "LIME-TB01-JIA")
    r = client_under.post(
        "/api/tan/batches",
        headers=h,
        json={
            "batch_code": "TAN-HTTP-DIRECT-BLOCKED",
            "vat_id": jia["vat_id"],
            "recipe_id": 1,
            "pool_id": None,
            "head_in": 10,
            "lime_card_id": jia["id"],
        },
    )
    assert r.status_code == 400
    assert "浸灰钟点未满" in r.json()["error"]


# ---------------------------------------------------------------------------
# 6. 总览页不得代签开鼓：无 dashboard 写路由，总览载荷不标可代签
# ---------------------------------------------------------------------------

def test_dashboard_has_no_proxy_drum_signoff_route():
    dashboard_posts = []
    for route in app.routes:
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", "")
        if methods and "POST" in methods and "/dashboard" in path:
            dashboard_posts.append(path)
    assert dashboard_posts == []


def test_overview_payload_never_marks_underclock_as_signable(client_under):
    h = _token(client_under)
    r = client_under.get("/api/lime/overview", headers=h)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["proxy_signoff"] is False
    jia_dose = next(
        d for d in data["dose_cards"] if d["dose_card_code"] == "LDOSE-TB01-JIA"
    )
    assert jia_dose["can_dose"] is False
    assert jia_dose["clock_full"] is False
    # 总览代签端点必须不存在（404/405），而不是悄悄开鼓
    r2 = client_under.post(
        "/api/dashboard/lime/LIME-TB01-JIA/sign-drum", headers=h
    )
    assert r2.status_code in (404, 405)


# ---------------------------------------------------------------------------
# 7. 工号口令与库卷按现网不动
# ---------------------------------------------------------------------------

def test_worker_credentials_and_bin_ledger_unchanged(conn_under):
    tanner = conn_under.execute(
        "SELECT username,password,role FROM users WHERE username='tanner'"
    ).fetchone()
    viewer = conn_under.execute(
        "SELECT username,password,role FROM users WHERE username='viewer'"
    ).fetchone()
    assert tanner["password"] == "bark-demo" and tanner["role"] == "工段长"
    assert viewer["password"] == "bark-demo" and viewer["role"] == "只读"
    codes = [
        r[0]
        for r in conn_under.execute(
            "SELECT bin_code FROM leather_bins ORDER BY id"
        ).fetchall()
    ]
    assert codes == ["BIN-A-01", "BIN-A-02", "BIN-B-01"]
    bin1 = conn_under.execute(
        "SELECT used_m2,status FROM leather_bins WHERE bin_code='BIN-A-01'"
    ).fetchone()
    assert bin1["used_m2"] == pytest.approx(45.0) and bin1["status"] == "在库"
