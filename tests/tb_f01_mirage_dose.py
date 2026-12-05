"""tb_f01_mirage_dose —— 第二面：鞣槽页「假绿」分治（tannbark-01）。

事故现象：浸灰钟点未满时，鞣槽页把该卡刷成「可投」的绿色假状态，
现场据此投鞣剂开鼓。本文件把「页面只能吃服务端权威钟点闸」钉死：

  1. 页面 backing API（/api/lime/dose-cards、readiness）对未满卡必须返回
     can_dose=false / clock_full=false 与「浸灰钟点未满」文案，任何字段
     都不得把未满表达成可投绿；
  2. 鞣槽页 frontend/js/views/batches.js 的投剂按钮必须绑定服务端
     can_dose/clock_full，不得用槽态/池态自行刷绿；
  3. 浸灰页 frontend/js/views/lime.js 必须存在且为导航首序工序页，
     五页（浸灰页、鞣槽页、总览页、库位页、登录页）资源与登录链路可达。

与 tb_f01_lime_clock（事务落库面）、tb_f01_race_lime（争用面）分治，
不用单点改动齐救三红。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app as app_module
from app import app
from backend import lime_fixture, store

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


@pytest.fixture()
def client_under(tmp_path, monkeypatch):
    db_file = tmp_path / "tb_f01_mirage.db"
    c = store.connect(db_file)
    store.bootstrap(c)
    # HTTP 路径走真实钟面，夹具偏移按装载时刻锚定，页面实时钟才与「已浸 3h」一致
    lime_fixture.materialize(c, kind="underclock")
    monkeypatch.setenv("TANNBARK_DB", str(db_file))
    app_module._conn = c
    with TestClient(app) as client:
        yield client
    app_module._conn = None
    c.close()


def _login(client: TestClient) -> dict:
    r = client.post(
        "/api/login", json={"username": "tanner", "password": "bark-demo"}
    )
    assert r.status_code == 200, r.text
    return {"X-Token": r.json()["token"]}


# ---------------------------------------------------------------------------
# 1. 数据契约：未满卡绝不能给出可投假绿
# ---------------------------------------------------------------------------

def test_dose_list_payload_is_authoritative_no_fake_green(client_under):
    h = _login(client_under)
    r = client_under.get("/api/lime/dose-cards", headers=h)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    jia = next(d for d in items if d["dose_card_code"] == "LDOSE-TB01-JIA")

    assert jia["clock_full"] is False
    assert jia["can_dose"] is False
    assert jia["status"] == "待投剂"
    assert "浸灰钟点未满" in jia["reason"]
    assert float(jia["elapsed_hours"]) == pytest.approx(3.0, abs=0.05)
    assert float(jia["required_hours"]) == pytest.approx(24.0)
    # 不得存在任何把它染绿的字段
    assert jia.get("green") is not True
    assert jia.get("dose_allowed") is not True
    assert jia.get("ready") is not True


def test_readiness_endpoint_underclock_and_full(client_under):
    h = _login(client_under)
    r = client_under.get(
        "/api/lime/dose-cards/LDOSE-TB01-JIA/readiness", headers=h
    )
    assert r.status_code == 200, r.text
    rd = r.json()["readiness"]
    assert rd["can_dose"] is False
    assert rd["clock_full"] is False
    assert "浸灰钟点未满" in rd["reason"]

    # 同库另备一张钟满卡（真实钟面锚定：规定 2h、3h 前起算 -> 已满）
    c = app_module._conn
    lime_fixture.materialize(c, kind="ready")
    r2 = client_under.get(
        "/api/lime/dose-cards/LDOSE-TB01-READY/readiness", headers=h
    )
    assert r2.status_code == 200, r2.text
    rd2 = r2.json()["readiness"]
    assert rd2["clock_full"] is True
    assert rd2["can_dose"] is True


def test_viewer_read_only_cannot_start_dose(client_under):
    r = client_under.post(
        "/api/login", json={"username": "viewer", "password": "bark-demo"}
    )
    h = {"X-Token": r.json()["token"]}
    r2 = client_under.post(
        "/api/lime/dose-cards/LDOSE-TB01-JIA/start", headers=h
    )
    assert r2.status_code == 401


# ---------------------------------------------------------------------------
# 2. 浸灰页：必须存在、吃服务端钟点、位于导航首序工序
# ---------------------------------------------------------------------------

def test_lime_page_asset_exists_and_binds_clock_gate(client_under):
    r = client_under.get("/assets/js/views/lime.js")
    assert r.status_code == 200, "浸灰页 frontend/js/views/lime.js 缺失"
    src = r.text
    assert "ViewLime" in src
    assert "can_dose" in src and "clock_full" in src
    assert "浸灰钟点未满" in src
    assert "BarkApi.limeCards" in src or "BarkApi.limeOverview" in src
    assert "BarkApi.limeDoseStart" in src


def test_index_registers_lime_page_before_tanning_page(client_under):
    idx = client_under.get("/").text
    assert 'js/views/lime.js' in idx
    assert 'js/views/batches.js' in idx
    # 页序：浸灰页脚本先于鞣槽页加载（起手核浸灰，再核鞣槽）
    assert idx.index("js/views/lime.js") < idx.index("js/views/batches.js")
    appjs = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    assert 'id: "lime"' in appjs
    assert appjs.index('id: "lime"') < appjs.index('id: "batches"')
    assert "ViewLime" in appjs


# ---------------------------------------------------------------------------
# 3. 鞣槽页：按钮状态只认服务端闸口，禁止本地把未满刷成可投假绿
# ---------------------------------------------------------------------------

def test_tanning_page_binds_server_gate_and_shows_honest_red(client_under):
    r = client_under.get("/assets/js/views/batches.js")
    assert r.status_code == 200
    src = r.text
    # 页面必须拉取浸灰投剂卡并以服务端 can_dose 作为唯一可投依据
    assert "BarkApi.limeDoseCards" in src
    assert "d.can_dose" in src or "dose.can_dose" in src
    assert "浸灰钟点未满" in src
    # 投剂开鼓按钮在 !can_dose 时必须禁用（绑定服务端闸口）
    assert ":disabled" in src and "can_dose" in src
    # 反向钉死：不得用槽态/池态自行推断「可投」的假绿启发式
    compact = src.replace(" ", "").replace("\n", "")
    assert "status==='浸泡中'?'ok'" not in compact
    assert "status==='鞣制中'?'ok'" not in compact
    # 正向钉死绑定：按钮禁用条件必须含服务端 can_dose 否判；
    # 标签配色必须由 can_dose 决定红绿（未满 -> bad 红），而非本地槽态
    assert "d.status !== '待投剂' || !d.can_dose" in src
    assert 'return d.can_dose ? "ok" : "bad"' in src
    assert "浸灰钟点未满·禁投" in src


def test_tanning_page_dose_action_calls_gated_endpoint(client_under):
    src = (FRONTEND / "js" / "views" / "batches.js").read_text(encoding="utf-8")
    assert "BarkApi.limeDoseStart" in src
    # 动作成功后必须刷新，使红/绿状态回到服务端权威值
    assert "await this.reload()" in src or "this.reload()" in src


# ---------------------------------------------------------------------------
# 4. 五页可达性：浸灰页 / 鞣槽页 / 总览页 / 库位页 / 登录页
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "asset",
    [
        "/",
        "/assets/js/app.js",
        "/assets/js/api.js",
        "/assets/js/views/lime.js",
        "/assets/js/views/batches.js",
        "/assets/js/views/dashboard.js",
        "/assets/js/views/bins.js",
        "/assets/css/tannbark.css",
    ],
)
def test_five_pages_and_assets_served(client_under, asset):
    r = client_under.get(asset)
    assert r.status_code == 200, asset


def test_login_page_contract_and_library_page_data(client_under):
    # 登录页（app.js 内联登录框）仍用现网工号口令
    appjs = (FRONTEND / "js" / "app.js").read_text(encoding="utf-8")
    assert 'loginForm.value.username' in appjs
    assert "tanner / bark-demo" in appjs
    h = _login(client_under)
    me = client_under.get("/api/me", headers=h).json()["user"]
    assert me["username"] == "tanner"
    # 库位页 backing API：库卷按现网
    bins = client_under.get("/api/bins", headers=h).json()["items"]
    assert [b["bin_code"] for b in bins] == ["BIN-A-01", "BIN-A-02", "BIN-B-01"]
    # 总览页 backing API 正常且含浸灰钟看板数据
    dash = client_under.get("/api/dashboard", headers=h)
    assert dash.status_code == 200
    ov = client_under.get("/api/lime/overview", headers=h)
    assert ov.status_code == 200 and ov.json()["ok"] is True


def test_frontend_js_syntax_valid_when_node_available():
    node = shutil.which("node")
    if not node:
        pytest.skip("环境无 node，跳过前端语法检查")
    for js in ["js/api.js", "js/app.js", "js/views/lime.js", "js/views/batches.js",
               "js/views/dashboard.js", "js/views/bins.js"]:
        p = FRONTEND / js
        proc = subprocess.run(
            [node, "--check", str(p)], capture_output=True, text=True, timeout=30
        )
        assert proc.returncode == 0, f"{js} 语法错误:\n{proc.stderr}"
