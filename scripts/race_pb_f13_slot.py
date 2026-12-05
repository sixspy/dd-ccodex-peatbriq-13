#!/usr/bin/env python3
"""race_pb_f13_slot · peatbriq-13 主链路竞速脚本。

夹具「双请求同格双占」：两个倒垛请求同时抢同一仓格的「仓格占用牌」，
验证唯一裁决落库——恰一胜一败、正式戳仅一枚、锁行唯一、won/lost 痕迹齐全。

用法：
    python scripts/race_pb_f13_slot.py                 # 直连 PEATBRIQ_DB（默认 data/peatbriq.db）
    python scripts/race_pb_f13_slot.py --db /tmp/r.db  # 指定库
    python scripts/race_pb_f13_slot.py --base-url http://127.0.0.1:13440
                                                       # 走运行中的服务（双工号 night / briquer）

退出码 0 = 裁决正确（PASS），1 = 出现双占 / 双成 / 无败痕等故障（FAIL）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import store, slot_flow, mutex  # noqa: E402


def _utc_tag() -> str:
    return time.strftime("%Y%m%d%H%M%S", time.gmtime()) + f"-{os.getpid()}"


def _verdict(checks: list[tuple[str, bool, str]]) -> int:
    print("=" * 64)
    ok_all = True
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        ok_all = ok_all and ok
    print("=" * 64)
    print("RACE_VERDICT:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


def run_direct(db_path: Path) -> int:
    """服务层真实并发：两个线程各开一条连接，Barrier 同步后同时抢牌。"""
    conn0 = store.bootstrap(db_path)
    tag = _utc_tag()
    slot_code = f"CG-RACE-{tag}"
    slot = slot_flow.create_slot(
        conn0,
        slot_code=slot_code,
        yard_slot=f"竞速格-{tag[-6:]}",
        slot_name="夜班竞速仓格",
        yard_zone="夜班竞速场",
        cap_tons=600,
        actor="race-script",
    )
    slot_id = slot["id"]
    lock_name = mutex.slot_lock_name(slot_code)
    conn0.close()

    barrier = threading.Barrier(2)
    outcomes: dict[str, dict] = {}

    def worker(key: str, actor: str, request_code: str) -> None:
        conn = store.open_db(db_path)
        try:
            barrier.wait(timeout=10)
            try:
                tok = slot_flow.claim_slot_token(
                    conn,
                    request_code=request_code,
                    actor=actor,
                    slot_id=slot_id,
                    stack_code="ST-一号",
                )
                outcomes[key] = {
                    "result": "win",
                    "actor": actor,
                    "request": request_code,
                    "token_code": tok["token_code"],
                    "lock_name": tok["lock_name"],
                }
            except slot_flow.SlotContention as e:
                outcomes[key] = {
                    "result": "lose",
                    "actor": actor,
                    "request": request_code,
                    "detail": str(e),
                }
        except Exception as e:  # 竞速中任何意外都记为故障
            outcomes[key] = {"result": "error", "actor": actor, "request": request_code,
                             "error": f"{type(e).__name__}: {e}"}
        finally:
            conn.close()

    req_a, req_b = f"RD-RACE-A-{tag}", f"RD-RACE-B-{tag}"
    threads = [
        threading.Thread(target=worker, args=("A", "night", req_a), name="race-A"),
        threading.Thread(target=worker, args=("B", "briquer", req_b), name="race-B"),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    audit = store.open_db(db_path)
    formal = store.fetchall(
        audit,
        "SELECT id, token_code, request_code, actor, status FROM slot_tokens "
        "WHERE slot_id=? AND status='正式'",
        (slot_id,),
    )
    holders = store.fetchall(
        audit, "SELECT lock_name, holder, generation FROM mutex_holders WHERE lock_name=?",
        (lock_name,),
    )
    traces = store.fetchall(
        audit,
        "SELECT actor, outcome FROM mutex_traces WHERE lock_name=? ORDER BY id",
        (lock_name,),
    )
    audit.close()

    wins = [o for o in outcomes.values() if o.get("result") == "win"]
    losses = [o for o in outcomes.values() if o.get("result") == "lose"]
    errors = [o for o in outcomes.values() if o.get("result") == "error"]
    trace_won = [t for t in traces if t["outcome"] == "won"]
    trace_lost = [t for t in traces if t["outcome"] == "lost"]

    print(f"夹具槽位: {slot_code} (id={slot_id})  锁名: {lock_name}")
    for key in ("A", "B"):
        o = outcomes.get(key, {})
        print(f"请求{key} {o.get('request')} / {o.get('actor')}: {o.get('result')} "
              f"{o.get('token_code') or o.get('detail') or o.get('error') or ''}")

    checks = [
        ("双请求均返回裁决", len(outcomes) == 2 and not errors,
         f"outcomes={ {k: v.get('result') for k, v in outcomes.items()} }"),
        ("恰一胜", len(wins) == 1, f"wins={[w['request'] for w in wins]}"),
        ("恰一败（争用落败）", len(losses) == 1, f"losses={[l['request'] for l in losses]}"),
        ("正式占用戳仅一枚（禁双枚正式戳）", len(formal) == 1,
         f"formal={[(t['token_code'], t['request_code']) for t in formal]}"),
        ("占用牌锁行唯一且持有方为胜方", len(holders) == 1 and wins and holders[0]["holder"] == wins[0]["actor"],
         f"holders={holders}"),
        ("争用痕迹一 won 一 lost（占用牌未双成）",
         len(trace_won) == 1 and len(trace_lost) >= 1,
         f"traces={[(t['actor'], t['outcome']) for t in traces]}"),
        ("败方无正式戳落库",
         all(t["request_code"] != losses[0]["request"] for t in formal) if losses else False,
         f"loser_request={losses[0]['request'] if losses else '-'}"),
    ]
    return _verdict(checks)


def _http_call(base: str, method: str, path: str, token: str | None, body: dict | None = None):
    url = base.rstrip("/") + path
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8") or "{}")
        except json.JSONDecodeError:
            payload = {}
        return e.code, payload


def run_http(base_url: str) -> int:
    tag = _utc_tag()
    status_a, login_a = _http_call(base_url, "POST", "/api/login", None,
                                   {"login_name": "night", "password": "night-demo"})
    status_b, login_b = _http_call(base_url, "POST", "/api/login", None,
                                   {"login_name": "briquer", "password": "peat-demo"})
    if status_a != 200 or status_b != 200:
        return _verdict([("双工号登录", False, f"night={status_a} briquer={status_b}")])
    tok_a, tok_b = login_a["token"], login_b["token"]

    sc, slot = _http_call(base_url, "POST", "/api/slots", tok_b, {
        "slot_code": f"CG-HTTP-{tag}", "yard_slot": f"HTTP竞速格-{tag[-6:]}", "cap_tons": 500})
    if sc not in (200,):
        return _verdict([("创建竞速仓格", False, f"{sc} {slot}")])
    slot_id = slot["id"]
    req_a, req_b = f"RD-HTTP-A-{tag}", f"RD-HTTP-B-{tag}"

    results: dict[str, tuple[int, dict]] = {}
    barrier = threading.Barrier(2)

    def call(key: str, token: str, req: str) -> None:
        barrier.wait(timeout=10)
        results[key] = _http_call(base_url, "POST", "/api/slot-tokens", token,
                                  {"request_code": req, "slot_id": slot_id})

    t1 = threading.Thread(target=call, args=("A", tok_a, req_a))
    t2 = threading.Thread(target=call, args=("B", tok_b, req_b))
    t1.start(); t2.start(); t1.join(timeout=30); t2.join(timeout=30)

    sc_slots, slots = _http_call(base_url, "GET", "/api/slots", tok_b)
    target = next((s for s in slots if s.get("id") == slot_id), None)
    sc_mutex, mutex_state = _http_call(base_url, "GET", "/api/mutex", tok_b)
    lock_name = mutex.slot_lock_name(f"CG-HTTP-{tag}")
    holders = [h for h in mutex_state.get("holders", []) if h["lock_name"] == lock_name]
    traces = [t for t in mutex_state.get("traces", []) if t["lock_name"] == lock_name]

    sa, ra = results.get("A", (0, {}))
    sb, rb = results.get("B", (0, {}))
    wins = [(k, st, body) for k, (st, body) in results.items() if st == 200]
    losses = [(k, st, body) for k, (st, body) in results.items() if st == 409]
    print(f"HTTP 夹具槽位: CG-HTTP-{tag} id={slot_id}")
    print(f"请求A night/{req_a}: HTTP {sa} {ra.get('token_code') or ra.get('detail')}")
    print(f"请求B briquer/{req_b}: HTTP {sb} {rb.get('token_code') or rb.get('detail')}")

    checks = [
        ("两请求均到达裁决", set(results) == {"A", "B"}, f"status={sa}/{sb}"),
        ("恰一 200 胜方", len(wins) == 1, f"wins={[w[0] for w in wins]}"),
        ("恰一 409 败方", len(losses) == 1, f"losses={[l[0] for l in losses]}"),
        ("占用页投影仅一枚正式戳", bool(target and target.get("active_token_code")),
         f"active={target and target.get('active_token_code')}"),
        ("锁行唯一", len(holders) == 1, f"holders={holders}"),
        ("争用痕迹 won/lost 不双成",
         sum(1 for t in traces if t["outcome"] == "won") == 1
         and sum(1 for t in traces if t["outcome"] == "lost") >= 1,
         f"traces={[(t['actor'], t['outcome']) for t in traces]}"),
        ("互斥接口可读", sc_mutex == 200 and sc_slots == 200, f"slots={sc_slots} mutex={sc_mutex}"),
    ]
    return _verdict(checks)


def main() -> int:
    parser = argparse.ArgumentParser(description="peatbriq-13 双请求抢仓格占用牌竞速")
    parser.add_argument("--db", default=os.environ.get("PEATBRIQ_DB", str(ROOT / "data" / "peatbriq.db")),
                        help="SQLite 库路径（保持 PEATBRIQ_DB / data/peatbriq.db 口径）")
    parser.add_argument("--base-url", default="", help="可选：对运行中的服务做 HTTP 竞速")
    args = parser.parse_args()
    if args.base_url:
        return run_http(args.base_url)
    return run_direct(Path(args.db))


if __name__ == "__main__":
    raise SystemExit(main())
