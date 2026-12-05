"""pb_f13_slot_token · 仓格占用牌唯一裁决（甲口径）。

甲：占用写入与占有锁共提交，败方整笔回滚、正式占用零新增。
本文件守护：发牌即唯一正式戳、串行/并发重复抢格败方 409 且不增正式行、
同请求幂等、释放后才可再发一枚（同时仍只一枚有效戳）。
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from backend import mutex, slot_flow, store
from backend.slot_token import run_double_request_race


def _make_slot(client, auth, code: str, **extra) -> int:
    body = {"slot_code": code, "yard_slot": f"场位-{code}", "slot_name": f"格-{code}",
            "yard_zone": "夜班垛场", "cap_tons": 500}
    body.update(extra)
    r = client.post("/api/slots", headers=auth, json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _login(client, name: str, password: str) -> dict:
    r = client.post("/api/login", json={"login_name": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_claim_issues_exactly_one_formal_stamp(client, auth):
    sid = _make_slot(client, auth, "CG-TK-01")
    r = client.post(
        "/api/slot-tokens",
        headers=auth,
        json={"request_code": "RD-TK-01", "slot_id": sid},
    )
    assert r.status_code == 200, r.text
    tok = r.json()
    assert tok["status"] == "正式"
    assert tok["token_code"].startswith("ZP-CG-TK-01-")
    assert tok["lock_name"] == "仓格占用牌:CG-TK-01"
    assert tok["actor"] == "briquer"

    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    formal = [t for t in tokens if t["status"] == "正式"]
    assert len(formal) == 1
    assert formal[0]["token_code"] == tok["token_code"]

    slots = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in slots if s["id"] == sid)
    assert slot["occupied"] is True
    assert slot["active_token_code"] == tok["token_code"]
    assert slot["active_request_code"] == "RD-TK-01"


def test_sequential_loser_gets_409_and_adds_no_formal_occupancy(client, auth):
    """甲红守卫：旧缺陷下败方仍增正式占用（双枚正式戳）。"""
    sid = _make_slot(client, auth, "CG-TK-02")
    win = client.post(
        "/api/slot-tokens", headers=auth,
        json={"request_code": "RD-TK-WIN", "slot_id": sid},
    )
    assert win.status_code == 200, win.text
    winner_code = win.json()["token_code"]

    lose = client.post(
        "/api/slot-tokens", headers=auth,
        json={"request_code": "RD-TK-LOSE", "slot_id": sid},
    )
    assert lose.status_code == 409
    detail = lose.json()["detail"]
    assert "占用牌" in detail or "裁决" in detail
    # 败方响应绝不携带可落账的新牌号
    assert "token_code" not in lose.json() or not lose.json().get("token_code")

    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    formal = [t for t in tokens if t["status"] == "正式"]
    assert len(formal) == 1
    assert formal[0]["request_code"] == "RD-TK-WIN"
    assert all(t["request_code"] != "RD-TK-LOSE" for t in tokens)

    state = client.get("/api/mutex", headers=auth).json()
    lock_rows = [h for h in state["holders"] if h["lock_name"] == "仓格占用牌:CG-TK-02"]
    assert len(lock_rows) == 1
    lock_traces = [t for t in state["traces"] if t["lock_name"] == "仓格占用牌:CG-TK-02"]
    assert any(t["outcome"] == "won" for t in lock_traces)
    assert any(t["outcome"] == "lost" for t in lock_traces)


def test_http_concurrent_double_request_fixture_one_wins_one_loses(client, auth):
    """夹具「双请求同格双占」走完整 HTTP 栈 + 线程并发。"""
    sid = _make_slot(client, auth, "CG-TK-RACE")
    barrier = threading.Barrier(2)
    results: dict[str, tuple[int, dict]] = {}

    def fire(key: str, req: str) -> None:
        barrier.wait(timeout=10)
        r = client.post(
            "/api/slot-tokens", headers=auth,
            json={"request_code": req, "slot_id": sid},
        )
        results[key] = (r.status_code, r.json())

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(fire, "A", "RD-TK-RACE-A")
        f2 = pool.submit(fire, "B", "RD-TK-RACE-B")
        f1.result(timeout=30)
        f2.result(timeout=30)

    statuses = sorted(st for st, _ in results.values())
    assert statuses == [200, 409], results
    winner = next(body for st, body in results.values() if st == 200)
    loser = next(body for st, body in results.values() if st == 409)
    assert winner["token_code"]
    assert loser.get("token_code") is None

    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    formal = [t for t in tokens if t["status"] == "正式"]
    assert len(formal) == 1
    assert formal[0]["token_code"] == winner["token_code"]
    assert formal[0]["request_code"] == winner["request_code"]

    slots = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in slots if s["id"] == sid)
    assert slot["active_token_code"] == winner["token_code"]

    state = client.get("/api/mutex", headers=auth).json()
    lock = "仓格占用牌:CG-TK-RACE"
    assert len([h for h in state["holders"] if h["lock_name"] == lock]) == 1
    won = [t for t in state["traces"] if t["lock_name"] == lock and t["outcome"] == "won"]
    lost = [t for t in state["traces"] if t["lock_name"] == lock and t["outcome"] == "lost"]
    assert len(won) == 1, f"占用牌双成：{won}"
    assert len(lost) >= 1


def test_service_thread_race_loser_transaction_rolls_back(tmp_path):
    """两条独立连接 + Barrier 的真实并发：败方整笔回滚，库中正式占用零新增。"""
    db_path = tmp_path / "slot_race.db"
    audit = run_double_request_race(
        db_path,
        slot_code="CG-TK-SVC",
        actor_a="night",
        actor_b="briquer",
        request_a="RD-SVC-A",
        request_b="RD-SVC-B",
    )
    outcomes = audit["outcomes"]
    wins = [o for o in outcomes.values() if o["won"]]
    losses = [o for o in outcomes.values() if not o["won"]]
    assert len(wins) == 1, outcomes
    assert len(losses) == 1, outcomes
    assert len(audit["formal"]) == 1
    assert audit["formal"][0]["request_code"] == wins[0]["request_code"]
    assert audit["holders"][0]["holder"] == wins[0]["actor"]
    assert {t["outcome"] for t in audit["traces"]} == {"won", "lost"}

    # 败方请求在正式戳表中彻底不存在（整笔回滚，而非留一行败态正式占用）
    conn = store.open_db(db_path)
    rows = store.fetchall(
        conn, "SELECT request_code, status FROM slot_tokens WHERE request_code=?",
        (losses[0]["request_code"],),
    )
    conn.close()
    assert rows == []


def test_same_request_retry_is_idempotent(client, auth):
    sid = _make_slot(client, auth, "CG-TK-IDEM")
    body = {"request_code": "RD-IDEM", "slot_id": sid}
    r1 = client.post("/api/slot-tokens", headers=auth, json=body)
    r2 = client.post("/api/slot-tokens", headers=auth, json=body)
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["token_code"] == r2.json()["token_code"]
    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    assert len([t for t in tokens if t["status"] == "正式"]) == 1


def test_release_then_reclaim_keeps_single_active_stamp(client, auth):
    sid = _make_slot(client, auth, "CG-TK-REL")
    t1 = client.post("/api/slot-tokens", headers=auth,
                     json={"request_code": "RD-REL-1", "slot_id": sid}).json()
    rel = client.post(f"/api/slot-tokens/{t1['token_code']}/release", headers=auth)
    assert rel.status_code == 200, rel.text
    assert rel.json()["status"] == "已释放"

    slots = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in slots if s["id"] == sid)
    assert slot["occupied"] is False
    assert slot["active_token_code"] is None

    t2 = client.post("/api/slot-tokens", headers=auth,
                     json={"request_code": "RD-REL-2", "slot_id": sid})
    assert t2.status_code == 200, t2.text
    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    active = [t for t in tokens if t["status"] == "正式"]
    assert len(active) == 1
    assert active[0]["token_code"] == t2.json()["token_code"]


def test_viewer_cannot_claim_token(client):
    h = _login(client, "viewer", "peat-demo")
    r = client.post("/api/slots", headers=h, json={"slot_code": "CG-TK-VIEW"})
    assert r.status_code == 401


def test_claim_by_numeric_path_ref_and_occupy_alias(client, auth):
    """`/api/slots/{数字id}/claim|occupy` 路径引用必须按主键定位仓格。"""
    sid = _make_slot(client, auth, "CG-TK-PATHREF")
    r = client.post(f"/api/slots/{sid}/claim", headers=auth,
                    json={"request_code": "RD-PATH-1"})
    assert r.status_code == 200, r.text
    assert r.json()["slot_code"] == "CG-TK-PATHREF"

    r2 = client.post(f"/api/slots/{sid}/occupy", headers=auth,
                     json={"request_code": "RD-PATH-2"})
    assert r2.status_code == 409
    # 编号形式的路径引用同样可用
    r3 = client.post("/api/slots/CG-TK-PATHREF/release", headers=auth)
    assert r3.status_code == 200, r3.text
    assert r3.json()["released"] is True
