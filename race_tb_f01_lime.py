#!/usr/bin/env python3
"""race_tb_f01_lime —— tb_f01 / tannbark-01「浸灰投剂卡」并发双请求脚本。

争用键：浸灰投剂卡（mutex kind=lime_dose_card, ref_id=投剂卡 id）。

用法：
    python race_tb_f01_lime.py                 # 端到端 HTTP 双请求（自建临时库）
    python race_tb_f01_lime.py --mode service # 服务层双连接线程竞态
    python race_tb_f01_lime.py --db data/tannbark.db --mode http

判定（退出码）：
    0  恰一个请求成功、一个被争用/重复闸拒绝，正式开鼓行唯一、投剂卡升正一次；
    2  出现「浸灰投剂卡双成」或落库边界被破坏（题目要求的红）；
    3  脚本/环境错误（服务未起等）。

pytest tests/tb_f01_race_lime.py 会以 importlib 加载本文件并调用
run_http_race() / run_service_race()。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import lime_flow, lime_fixture, store  # noqa: E402

DOSE_CODE = "LDOSE-TB01-READY"
BATCH_CODE = "TAN-TB01-READY"
LOGIN = {"username": "tanner", "password": "bark-demo"}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


def _http_json(method: str, url: str, payload: dict | None = None,
               token: str | None = None, timeout: float = 15.0) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return exc.code, {"error": raw[:300]}


def _wait_health(base: str, proc: subprocess.Popen, log_path: Path, timeout: float) -> None:
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:] if log_path.exists() else ""
            raise RuntimeError(f"uvicorn 提前退出 code={proc.returncode}\n{tail}")
        try:
            status, _ = _http_json("GET", f"{base}/api/health", timeout=2.0)
            if status == 200:
                return
        except Exception as exc:  # 服务尚未起来
            last_err = str(exc)
        time.sleep(0.3)
    raise TimeoutError(f"等待服务健康超时：{last_err}")


def _db_verdict(db_path: str) -> dict:
    c = sqlite3.connect(db_path)
    try:
        formal_rows = int(
            c.execute("SELECT COUNT(*) FROM tan_batches WHERE batch_code=?", (BATCH_CODE,)).fetchone()[0]
        )
        row = c.execute(
            "SELECT status, batch_id FROM lime_dose_cards WHERE dose_card_code=?", (DOSE_CODE,)
        ).fetchone()
        dose_status = row[0] if row else "MISSING"
        dose_batch_id = row[1] if row else None
        lock_rows = int(
            c.execute(
                "SELECT COUNT(*) FROM mutex_locks WHERE kind=? AND ref_id IN "
                "(SELECT id FROM lime_dose_cards WHERE dose_card_code=?)",
                (lime_flow.LOCK_KIND, DOSE_CODE),
            ).fetchone()[0]
        )
    finally:
        c.close()
    return {
        "formal_rows": formal_rows,
        "dose_card_status": dose_status,
        "dose_batch_id": dose_batch_id,
        "residual_lock_rows": lock_rows,
    }


def prepare_race_db(db_path: str | None = None) -> str:
    if db_path is None:
        db_path = str(Path(tempfile.mkdtemp(prefix="race_tb01_")) / "race_tb01.db")
    c = store.connect(Path(db_path))
    try:
        store.bootstrap(c)
        lime_fixture.materialize(c, kind="ready")  # 默认真实钟面，保证钟满
    finally:
        c.close()
    return db_path


# ---------------------------------------------------------------------------
# B. 端到端：真实 HTTP 并发双请求
# ---------------------------------------------------------------------------

def run_http_race(db_path: str | None = None, port: int | None = None,
                  timeout: float = 45.0) -> dict:
    db_path = prepare_race_db(db_path)
    port = port or _free_port()
    base = f"http://127.0.0.1:{port}"
    log_path = Path(db_path).parent / "race_tb_f01_uvicorn.log"
    env = os.environ.copy()
    env["TANNBARK_DB"] = db_path

    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ROOT), env=env, stdout=log_fh, stderr=subprocess.STDOUT,
    )
    responses: list[dict] = []
    try:
        _wait_health(base, proc, log_path, timeout)
        status, body = _http_json("POST", f"{base}/api/login", LOGIN, timeout=10)
        if status != 200:
            raise RuntimeError(f"登录失败 {status}: {body}")
        token = body["token"]

        barrier = threading.Barrier(2)
        lock = threading.Lock()

        def fire(tag: str) -> None:
            barrier.wait(timeout=10)
            st, bd = _http_json(
                "POST", f"{base}/api/lime/dose-cards/{DOSE_CODE}/start", token=token, timeout=20
            )
            with lock:
                responses.append({"tag": tag, "status": st, "body": bd})

        with ThreadPoolExecutor(max_workers=2) as pool:
            futs = [pool.submit(fire, "req-A"), pool.submit(fire, "req-B")]
            for f in futs:
                f.result(timeout=40)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log_fh.close()

    verdict = _db_verdict(db_path)
    success = sum(1 for r in responses if r["status"] == 200)
    rejected = len(responses) - success
    double_success = success >= 2 or verdict["formal_rows"] != 1 or verdict["dose_card_status"] != "已投剂开鼓"
    return {
        "mode": "http",
        "db_path": db_path,
        "port": port,
        "responses": responses,
        "success": success,
        "rejected": rejected,
        "double_success": bool(double_success),
        **verdict,
    }


# ---------------------------------------------------------------------------
# A. 服务层：双独立连接 + 屏障线程
# ---------------------------------------------------------------------------

def run_service_race(db_path: str | None = None) -> dict:
    db_path = prepare_race_db(db_path)
    user = lime_fixture.ACTOR
    outcomes: list[tuple[str, str]] = []
    barrier = threading.Barrier(2)
    lock = threading.Lock()

    def worker(tag: str) -> None:
        c = store.connect(Path(db_path))
        try:
            barrier.wait(timeout=10)
            try:
                out = lime_flow.start_dose_card(c, user, DOSE_CODE)
                with lock:
                    outcomes.append((tag, "ok", out["batch"]["batch_code"]))
            except Exception as exc:  # noqa: BLE001 - 竞态败者的各类拒绝都要记录
                with lock:
                    outcomes.append((tag, "err", f"{type(exc).__name__}:{exc}"))
        finally:
            c.close()

    threads = [threading.Thread(target=worker, args=(t,), name=f"race-{t}") for t in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    verdict = _db_verdict(db_path)
    success = sum(1 for _, kind, _ in outcomes if kind == "ok")
    rejected = len(outcomes) - success
    double_success = success >= 2 or verdict["formal_rows"] != 1
    return {
        "mode": "service",
        "db_path": db_path,
        "outcomes": [{"tag": t, "kind": k, "detail": d} for t, k, d in outcomes],
        "success": success,
        "rejected": rejected,
        "double_success": bool(double_success),
        **verdict,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _print_report(result: dict) -> int:
    print("=" * 72)
    print(f"tb_f01 浸灰投剂卡并发双请求竞态 · mode={result['mode']}")
    print(f"争用键：{lime_flow.CONTENTION_KEY}（{lime_flow.LOCK_KIND}#{DOSE_CODE}）")
    print(f"数据库：{result['db_path']}")
    if result["mode"] == "http":
        for r in result["responses"]:
            err = r["body"].get("error") if isinstance(r["body"], dict) else ""
            print(f"  请求 {r['tag']}: HTTP {r['status']} {err or r['body']}")
    else:
        for o in result["outcomes"]:
            print(f"  线程 {o['tag']}: {o['kind']} {o['detail']}")
    print(
        f"  成功={result['success']} 拒绝={result['rejected']} "
        f"正式开鼓行={result['formal_rows']} 投剂卡状态={result['dose_card_status']} "
        f"残留锁={result.get('residual_lock_rows', '-')}"
    )
    if result["double_success"]:
        print("  判定：红 —— 浸灰投剂卡双成/落库边界被破坏，必须修复！")
        return 2
    if result["success"] == 1 and result["rejected"] == 1 and result["formal_rows"] == 1:
        print("  判定：绿 —— 恰一成功一拒绝，正式区唯一行，争用闸成立。")
        return 0
    print("  判定：异常 —— 未满足 1 成功 / 1 拒绝 / 唯一正式行。")
    return 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="tb_f01 浸灰投剂卡并发双请求脚本")
    parser.add_argument("--mode", choices=["http", "service", "both"], default="http")
    parser.add_argument("--db", default=None, help="复用/指定 SQLite 库路径（默认自建临时库）")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        code = 0
        if args.mode in ("service", "both"):
            code = _print_report(run_service_race(args.db)) or code
        if args.mode in ("http", "both"):
            code = _print_report(run_http_race(db_path=args.db, port=args.port)) or code
        return code
    except Exception as exc:  # noqa: BLE001
        print(f"[race_tb_f01_lime] 脚本错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
