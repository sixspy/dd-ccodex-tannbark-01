"""tb_f01_race_lime —— 第三面：争用键「浸灰投剂卡」并发双请求（tannbark-01）。

争用段另起，与钟点事务面、页面假绿面分治。
红线断言：同一张「浸灰投剂卡」（LDOSE-TB01-READY，钟点已满的争用夹具）
被两个并发请求同时投剂开鼓时，禁止双成 —— 恰有一个成功、一个被争用闸
拒绝，且正式区只有一条 TAN-TB01-READY 开鼓行。若实现允许双成，本文件
断言失败（见红）。

两层验证：
  A. 服务层：两个独立 sqlite 连接 + 屏障线程，直打 lime_flow.start_dose_card；
  B. 端到端：加载仓库根的并发双请求脚本 race_tb_f01_lime.py，由它拉起
     uvicorn 子进程并发出两个真实 HTTP 请求。
"""
from __future__ import annotations

import importlib.util
import threading
from pathlib import Path

import pytest

from backend import lime_flow, lime_fixture, store

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "race_tb_f01_lime.py"

USER = {"id": 1, "username": "tanner", "display_name": "鞣制工", "role": "工段长"}
FREEZE = lime_fixture.FREEZE
DOSE_CODE = "LDOSE-TB01-READY"
BATCH_CODE = "TAN-TB01-READY"


@pytest.fixture()
def ready_db(tmp_path):
    """确定性服务级竞态库：夹具与调用都用 FREEZE 钟面。"""
    db = tmp_path / "tb_f01_race.db"
    c = store.connect(db)
    store.bootstrap(c)
    lime_fixture.materialize(c, kind="ready", now=FREEZE)
    c.close()
    return db


@pytest.fixture()
def ready_http_db(tmp_path):
    """HTTP 脚本库：服务端用真实钟面，夹具按装载时刻锚定（钟满）。"""
    db = tmp_path / "tb_f01_race_http.db"
    c = store.connect(db)
    store.bootstrap(c)
    lime_fixture.materialize(c, kind="ready")
    c.close()
    return db


def _count(db: Path, sql: str, args=()) -> int:
    c = store.connect(db)
    try:
        return int(c.execute(sql, args).fetchone()[0])
    finally:
        c.close()


def _load_race_script():
    spec = importlib.util.spec_from_file_location("race_tb_f01_lime", SCRIPT_PATH)
    assert spec and spec.loader, "race_tb_f01_lime.py 并发双请求脚本缺失"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# A. 服务层并发：双独立连接，屏障齐发
# ---------------------------------------------------------------------------

def test_concurrent_service_race_dose_card_double_success_is_red(ready_db):
    outcomes: list[tuple[str, str]] = []
    barrier = threading.Barrier(2)
    results_lock = threading.Lock()

    def worker(tag: str) -> None:
        c = store.connect(ready_db)
        try:
            barrier.wait(timeout=10)
            try:
                out = lime_flow.start_dose_card(c, USER, DOSE_CODE, now=FREEZE)
                with results_lock:
                    outcomes.append(("ok", out["batch"]["batch_code"]))
            except Exception as exc:  # 争用/重复/业务拒绝都算未双成
                with results_lock:
                    outcomes.append(("err", f"{type(exc).__name__}:{exc}"))
        finally:
            c.close()

    t1 = threading.Thread(target=worker, args=("A",), name="lime-race-A")
    t2 = threading.Thread(target=worker, args=("B",), name="lime-race-B")
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)
    assert not t1.is_alive() and not t2.is_alive(), "竞态线程超时"

    oks = [o for o in outcomes if o[0] == "ok"]
    errs = [o for o in outcomes if o[0] == "err"]

    # 核心红线：浸灰投剂卡双成必须红 —— 只允许一个成功
    assert len(oks) == 1, f"浸灰投剂卡双成！outcomes={outcomes}"
    assert len(errs) == 1, f"应当恰有一个争用失败者，outcomes={outcomes}"
    err_text = errs[0][1]
    assert any(
        kw in err_text
        for kw in ("浸灰投剂卡", "占用", "争用", "已投剂", "已升正", "重复", "待投剂")
    ), f"失败者应命中争用/重复闸口：{err_text}"

    # 落库唯一：正式开鼓行恰好一条，投剂卡升正一次
    assert _count(
        ready_db, "SELECT COUNT(*) FROM tan_batches WHERE batch_code=?", (BATCH_CODE,)
    ) == 1
    assert _count(
        ready_db,
        "SELECT COUNT(*) FROM lime_dose_cards WHERE dose_card_code=? AND status='已投剂开鼓'",
        (DOSE_CODE,),
    ) == 1
    assert _count(
        ready_db,
        "SELECT COUNT(*) FROM lime_dose_cards WHERE dose_card_code=? AND batch_id IS NOT NULL",
        (DOSE_CODE,),
    ) == 1


def test_mutex_key_is_chinese_lime_dose_card(ready_db):
    # 争用键名与锁 kind 的对应关系必须显式可查
    assert lime_flow.CONTENTION_KEY == "浸灰投剂卡"
    c = store.connect(ready_db)
    try:
        dose = lime_flow.get_dose_card(c, dose_card_code=DOSE_CODE)
        assert dose is not None
        # 锁服务以 kind=lime_dose_card + ref_id=投剂卡 id 落 mutex_locks 唯一键
        from backend import mutex

        mutex.acquire(c, lime_flow.LOCK_KIND, int(dose["id"]), "probe-holder-1")
        row = c.execute(
            "SELECT kind, ref_id, holder FROM mutex_locks WHERE kind=? AND ref_id=?",
            (lime_flow.LOCK_KIND, int(dose["id"])),
        ).fetchone()
        assert row is not None and row["holder"] == "probe-holder-1"
        # 另一请求令牌不得抢占（同实体不同持有者 -> 争用失败）
        with pytest.raises(PermissionError):
            mutex.acquire(c, lime_flow.LOCK_KIND, int(dose["id"]), "probe-holder-2")
        mutex.release(c, lime_flow.LOCK_KIND, int(dose["id"]), "probe-holder-1")
    finally:
        c.close()


# ---------------------------------------------------------------------------
# B. 端到端：race_tb_f01_lime.py 并发双请求脚本
# ---------------------------------------------------------------------------

def test_race_script_http_dual_request_single_success(ready_http_db):
    script = _load_race_script()
    result = script.run_http_race(db_path=str(ready_http_db), timeout=45)
    assert result["success"] == 1, result
    assert result["rejected"] == 1, result
    assert result["double_success"] is False, result
    assert result["formal_rows"] == 1, result
    assert result["dose_card_status"] == "已投剂开鼓", result
    # 两个 HTTP 请求都必须拿到明确响应（不是连接崩溃）
    assert len(result["responses"]) == 2, result
    statuses = sorted(r["status"] for r in result["responses"])
    assert statuses[0] < 500 and statuses[1] < 500, result
