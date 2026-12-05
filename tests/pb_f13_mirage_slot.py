"""pb_f13_mirage_slot · 幻影状态分测（假双占 / 假牌已发 / 假垛可倒）。

乙红守卫：占用页把败方刷成已占。本文件从三个幻影入口验证：
1. 假双占：同格第二枚正式戳在数据库层即被部分唯一索引拒绝，读模型只投影一枚；
2. 假牌已发：伪造 / 跨格 / 已释放牌号不能驱动倒垛；
3. 假垛可倒：不存在的垛、无正式证链的满吨垛不能倒垛；
并核验占用页 / 垛场页 / 倒垛页 / 总览页 / 登录页与导航页序。
"""
from __future__ import annotations

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend import mutex, slot_flow, store


def _login(client, name: str, password: str) -> dict:
    r = client.post("/api/login", json={"login_name": name, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _slot(client, auth, code: str) -> int:
    r = client.post("/api/slots", headers=auth,
                    json={"slot_code": code, "yard_slot": f"幻影格-{code}", "cap_tons": 400})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _claim(client, auth, sid: int, req: str) -> dict:
    r = client.post("/api/slot-tokens", headers=auth,
                    json={"request_code": req, "slot_id": sid})
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 假双占 ----------

def test_fake_double_occupancy_blocked_by_partial_unique_index(tmp_path):
    """绕过服务直接插第二枚正式戳，也必须被 ux_slot_token_active 拒绝。"""
    db_path = tmp_path / "mirage_double.db"
    conn = store.bootstrap(db_path)
    slot = slot_flow.create_slot(conn, slot_code="CG-MIR-DOUBLE", actor="t")
    sid = slot["id"]
    tok = slot_flow.claim_slot_token(
        conn, request_code="RD-MIR-1", actor="night", slot_id=sid
    )
    assert tok["status"] == "正式"

    now = "2026-12-05T00:00:00+00:00"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            """INSERT INTO slot_tokens(
                 token_code, slot_id, slot_code, request_code, actor, status, stamped_at)
               VALUES (?,?,?,?,?,'正式',?)""",
            ("ZP-FAKE-DOUBLE", sid, "CG-MIR-DOUBLE", "RD-MIR-FAKE2", "ghost", now),
        )
        conn.commit()
    conn.rollback()

    formal = store.fetchall(
        conn, "SELECT token_code FROM slot_tokens WHERE slot_id=? AND status='正式'", (sid,)
    )
    assert [t["token_code"] for t in formal] == [tok["token_code"]]
    conn.close()


def test_lost_trace_alone_does_not_project_as_occupied(client, auth):
    """只有争用痕、没有正式戳的仓格，占用页数据必须显示空闲（败方不被刷成已占）。"""
    sid = _slot(client, auth, "CG-MIR-TRACE")
    # 直接在应用库的锁争用表里补一条 lost 痕（模拟败方痕迹），但不发正式牌。
    import app as app_mod

    conn = app_mod.db()
    mutex.record_loss(conn, mutex.slot_lock_name("CG-MIR-TRACE"), "ghost-worker")

    slots = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in slots if s["id"] == sid)
    assert slot["occupied"] is False
    assert slot["active_token_code"] is None
    assert slot["active_actor"] is None

    board = client.get("/api/occupancy", headers=auth).json()
    board_slot = next(s for s in board["slots"] if s["id"] == sid)
    assert board_slot["occupied"] is False
    assert any(t["outcome"] == "lost" for t in board["contests"])


def test_race_page_projection_marks_only_winner_occupied(client, auth):
    """乙红核心：并发赛后占用页投影只把胜方刷成已占，败方只在争用痕里。"""
    sid = _slot(client, auth, "CG-MIR-RACE")
    barrier = threading.Barrier(2)
    results = {}

    def fire(key, req):
        barrier.wait(timeout=10)
        r = client.post("/api/slot-tokens", headers=auth,
                        json={"request_code": req, "slot_id": sid})
        results[key] = (r.status_code, r.json())

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(fire, "A", "RD-MIR-RACE-A")
        f2 = pool.submit(fire, "B", "RD-MIR-RACE-B")
        f1.result(30)
        f2.result(30)

    win_key = next(k for k, (st, _) in results.items() if st == 200)
    lose_key = next(k for k, (st, _) in results.items() if st == 409)
    winner_req = f"RD-MIR-RACE-{win_key}"
    loser_req = f"RD-MIR-RACE-{lose_key}"
    winner_token = results[win_key][1]["token_code"]

    slots = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in slots if s["id"] == sid)
    assert slot["occupied"] is True
    assert slot["active_token_code"] == winner_token
    assert slot["active_request_code"] == winner_req

    tokens = client.get(f"/api/slot-tokens?slot_id={sid}", headers=auth).json()
    assert [t["request_code"] for t in tokens if t["status"] == "正式"] == [winner_req]
    assert all(t["request_code"] != loser_req for t in tokens)

    state = client.get("/api/mutex", headers=auth).json()
    lock = "仓格占用牌:CG-MIR-RACE"
    traces = [t for t in state["traces"] if t["lock_name"] == lock]
    assert any(t["outcome"] == "lost" for t in traces)
    assert sum(1 for t in traces if t["outcome"] == "won") == 1


# ---------- 假牌已发 ----------

def test_forged_token_cannot_drive_relocation(client, auth):
    sid = _slot(client, auth, "CG-MIR-FAKETOKEN")
    _claim(client, auth, sid, "RD-MIR-REAL")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={
            "relocate_code": "DD-MIR-FORGE",
            "stack_id": 1,
            "slot_id": sid,
            "token_code": "ZP-FAKE-NOT-ISSUED",
        },
    )
    assert r.status_code == 400
    assert "占用牌" in r.json()["detail"]
    assert client.get("/api/relocations", headers=auth).json() == []
    tokens = client.get("/api/slot-tokens", headers=auth).json()
    assert all(t["token_code"] != "ZP-FAKE-NOT-ISSUED" for t in tokens)


def test_token_from_other_slot_rejected(client, auth):
    s1 = _slot(client, auth, "CG-MIR-CROSS-1")
    s2 = _slot(client, auth, "CG-MIR-CROSS-2")
    t2 = _claim(client, auth, s2, "RD-MIR-CROSS2")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-CROSS", "stack_id": 1, "slot_id": s1,
              "token_code": t2["token_code"]},
    )
    assert r.status_code == 400
    assert "不一致" in r.json()["detail"]
    assert client.get("/api/relocations", headers=auth).json() == []


def test_released_token_cannot_relocate(client, auth):
    sid = _slot(client, auth, "CG-MIR-OLDTOKEN")
    tok = _claim(client, auth, sid, "RD-MIR-OLD")
    rel = client.post(f"/api/slot-tokens/{tok['token_code']}/release", headers=auth)
    assert rel.status_code == 200
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-OLD", "stack_id": 1, "slot_id": sid,
              "token_code": tok["token_code"]},
    )
    assert r.status_code == 400
    assert "已释放" in r.json()["detail"]


def test_valid_token_relocation_moves_real_stack(client, auth):
    """正向对照：真垛 + 真牌 + 空垛（无吨）证链闸放行，垛场位更新。"""
    sid = _slot(client, auth, "CG-MIR-REALMOVE")
    tok = _claim(client, auth, sid, "RD-MIR-MOVE")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-OK", "stack_code": "ST-一号", "slot_id": sid,
              "token_code": tok["token_code"]},
    )
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["to_slot_code"] == "CG-MIR-REALMOVE"
    assert rec["token_code"] == tok["token_code"]
    stacks = client.get("/api/stacks", headers=auth).json()
    st1 = next(s for s in stacks if s["stack_code"] == "ST-一号")
    target = client.get("/api/slots", headers=auth).json()
    slot = next(s for s in target if s["id"] == sid)
    assert st1["yard_slot"] == (slot["yard_slot"] or slot["slot_code"])


# ---------- 假垛可倒 ----------

def test_nonexistent_stack_id_rejected(client, auth):
    sid = _slot(client, auth, "CG-MIR-NOSTACK")
    _claim(client, auth, sid, "RD-MIR-NOSTACK")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-NOID", "stack_id": 999999, "slot_id": sid},
    )
    assert r.status_code == 404
    assert "垛" in r.json()["detail"]
    assert client.get("/api/relocations", headers=auth).json() == []


def test_phantom_stack_code_rejected(client, auth):
    sid = _slot(client, auth, "CG-MIR-PHANTOM")
    _claim(client, auth, sid, "RD-MIR-PHANTOM")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-PHANTOM", "stack_code": "ST-幻影垛", "slot_id": sid},
    )
    assert r.status_code == 404
    assert client.get("/api/relocations", headers=auth).json() == []


def test_loaded_stack_without_cert_chain_rejected(client, auth):
    """有存量吨却无合格正式热值证链的垛 = 幻影可倒风险，策略闸拦截。"""
    import app as app_mod

    conn = app_mod.db()
    now = "2026-12-05T01:00:00+00:00"
    conn.execute(
        """INSERT INTO stack_pallets(stack_code, yard_slot, cap_tons, remain_tons, status, updated_at)
           VALUES ('ST-假满垛', '幻影位', 900, 80, '在储', ?)""",
        (now,),
    )
    conn.commit()

    sid = _slot(client, auth, "CG-MIR-CHAIN")
    _claim(client, auth, sid, "RD-MIR-CHAIN")
    r = client.post(
        "/api/relocations",
        headers=auth,
        json={"relocate_code": "DD-MIR-CHAIN", "stack_code": "ST-假满垛", "slot_id": sid},
    )
    assert r.status_code == 400
    assert "热值证链" in r.json()["detail"]
    assert client.get("/api/relocations", headers=auth).json() == []


# ---------- 页序与页面接线 ----------

def test_five_pages_served_and_markers(client):
    for page, marker in [
        ("/slot.html", 'data-page="slot"'),
        ("/stack.html", 'data-page="stack"'),
        ("/relocate.html", 'data-page="relocate"'),
        ("/index.html", 'id="vue-hero"'),
        ("/login.html", 'id="login-form"'),
    ]:
        r = client.get(page)
        assert r.status_code == 200, page
        assert marker in r.text, (page, marker)


def test_nav_order_is_slot_stack_relocate_home():
    shell = Path(__file__).resolve().parents[1] / "frontend" / "assets" / "vue-shell.js"
    js = shell.read_text(encoding="utf-8")
    # 只看导航数组里的条目（h:'/x.html'），避开 isActive 中的同名字符串。
    entries = [f"h:'{href}'" for href in
               ("/slot.html", "/stack.html", "/relocate.html", "/index.html")]
    positions = [js.index(e) for e in entries]
    assert positions == sorted(positions), "导航页序必须为 占用页→垛场页→倒垛页→总览页"
    for label in ("占用页", "垛场页", "倒垛页", "总览页"):
        assert label in js


def test_slot_page_scripts_wire_race_and_projection():
    root = Path(__file__).resolve().parents[1] / "frontend"
    app_js = (root / "assets" / "app.js").read_text(encoding="utf-8")
    slot_html = (root / "slot.html").read_text(encoding="utf-8")
    relocate_html = (root / "relocate.html").read_text(encoding="utf-8")
    assert 'data-page="slot"' in slot_html
    assert 'data-page="relocate"' in relocate_html
    for needle in (
        "renderSlot", "renderRelocate", "/api/slot-tokens", "/api/relocations",
        "Promise.allSettled", "仓格占用牌", "active_token_code",
    ):
        assert needle in app_js, needle
