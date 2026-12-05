"""pb_f13_race_slot · 争用红守卫：「仓格占用牌」不得双成。

覆盖三层竞速：
1. 锁名契约 ``仓格占用牌:<slot_code>``；
2. 锁争用服务 ``mutex.acquire`` 在两条独立连接 + Barrier 下只允许一方成功，
   败方 409 并落 lost 痕（旧 check-then-act 实现会两条 won、锁行被覆盖）；
3. HTTP 双请求同格竞速后 /api/mutex 恰一枚持锁行、恰一条 won；
4. 交付脚本 scripts/race_pb_f13_slot.py 子进程跑通并输出 RACE_VERDICT: PASS。
"""
from __future__ import annotations

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import HTTPException

from backend import mutex, store
from backend.slot_token import run_double_request_race

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "race_pb_f13_slot.py"


def test_lock_name_contract():
    assert mutex.LOCK_FAMILY == "仓格占用牌"
    assert mutex.slot_lock_name("CG-Y1") == "仓格占用牌:CG-Y1"
    assert mutex.slot_lock_name("甲格") == "仓格占用牌:甲格"


def test_mutex_acquire_race_single_winner(tmp_path):
    db_path = tmp_path / "lock_race.db"
    store.bootstrap(db_path)
    lock_name = "仓格占用牌:CG-LOCK-RACE"
    barrier = threading.Barrier(2)
    outcomes: dict[str, dict] = {}

    def worker(key: str, actor: str) -> None:
        conn = store.open_db(db_path)
        try:
            barrier.wait(timeout=10)
            try:
                info = mutex.acquire(conn, lock_name, actor)
                outcomes[key] = {"ok": True, "generation": info["generation"], "holder": info["holder"]}
            except HTTPException as e:
                outcomes[key] = {"ok": False, "status": e.status_code, "detail": e.detail}
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("A", "night-a")),
        threading.Thread(target=worker, args=("B", "night-b")),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    wins = [k for k, v in outcomes.items() if v["ok"]]
    losses = [k for k, v in outcomes.items() if not v["ok"]]
    assert len(wins) == 1, outcomes
    assert len(losses) == 1, outcomes
    assert outcomes[losses[0]]["status"] == 409

    conn = store.open_db(db_path)
    holders = store.fetchall(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    traces = store.fetchall(
        conn, "SELECT actor, outcome FROM mutex_traces WHERE lock_name=? ORDER BY id",
        (lock_name,),
    )
    conn.close()

    assert len(holders) == 1
    winner_actor = outcomes[wins[0]]["holder"]
    assert holders[0]["holder"] == winner_actor
    won = [t for t in traces if t["outcome"] == "won"]
    lost = [t for t in traces if t["outcome"] == "lost"]
    assert len(won) == 1, f"占用牌双成（两条 won）：{traces}"
    assert len(lost) == 1
    assert won[0]["actor"] == winner_actor


def test_double_request_race_helper_verdict(tmp_path):
    """复用 slot_token.run_double_request_race 的夹具级审计。"""
    audit = run_double_request_race(
        tmp_path / "helper_race.db",
        slot_code="CG-HELPER-RACE",
        actor_a="night",
        actor_b="briquer",
        request_a="RD-HELPER-A",
        request_b="RD-HELPER-B",
    )
    assert audit["lock_name"] == "仓格占用牌:CG-HELPER-RACE"
    assert len(audit["formal"]) == 1
    assert len(audit["holders"]) == 1
    assert sum(1 for t in audit["traces"] if t["outcome"] == "won") == 1
    assert sum(1 for t in audit["traces"] if t["outcome"] == "lost") == 1


def test_http_race_lock_not_double_succeeded(client, auth):
    r = client.post("/api/slots", headers=auth,
                    json={"slot_code": "CG-HTTP-RACE", "yard_slot": "HTTP竞速格", "cap_tons": 300})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    lock = "仓格占用牌:CG-HTTP-RACE"

    barrier = threading.Barrier(2)
    results = {}

    def fire(key: str, req: str) -> None:
        barrier.wait(timeout=10)
        resp = client.post("/api/slot-tokens", headers=auth,
                           json={"request_code": req, "slot_id": sid})
        results[key] = resp.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(fire, "A", "RD-HTTP-RACE-A")
        f2 = pool.submit(fire, "B", "RD-HTTP-RACE-B")
        f1.result(30)
        f2.result(30)

    assert sorted(results.values()) == [200, 409], results

    state = client.get("/api/mutex", headers=auth).json()
    holders = [h for h in state["holders"] if h["lock_name"] == lock]
    traces = [t for t in state["traces"] if t["lock_name"] == lock]
    assert len(holders) == 1
    assert sum(1 for t in traces if t["outcome"] == "won") == 1
    assert sum(1 for t in traces if t["outcome"] == "lost") >= 1

    # /api/occupancy 看板同样给出唯一占用与争用痕
    board = client.get("/api/occupancy", headers=auth).json()
    slot = next(s for s in board["slots"] if s["slot_code"] == "CG-HTTP-RACE")
    assert slot["occupied"] is True
    assert slot["active_token_code"]
    assert any(t["lock_name"] == lock and t["outcome"] == "lost" for t in board["contests"])


def test_race_script_passes(tmp_path):
    """交付脚本 race_pb_f13_slot 必须可独立跑通并输出 PASS。"""
    assert SCRIPT.is_file(), SCRIPT
    db_path = tmp_path / "script_race.db"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--db", str(db_path)],
        capture_output=True,
        text=True,
        timeout=90,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    assert "RACE_VERDICT: PASS" in proc.stdout
    assert "禁双枚正式戳" in proc.stdout or "正式占用戳仅一枚" in proc.stdout
    # 脚本确实在指定库中留下唯一正式戳
    conn = store.open_db(db_path)
    try:
        n = conn.execute("SELECT COUNT(*) FROM slot_tokens WHERE status='正式'").fetchone()[0]
    finally:
        conn.close()
    assert n == 1
