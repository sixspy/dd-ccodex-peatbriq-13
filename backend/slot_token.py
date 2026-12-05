"""仓格占用牌服务的命名兼容模块（f13）。

主实现位于 :mod:`backend.slot_flow`（仓格占用服务 + 倒垛协同服务）。
本模块把占用牌裁决相关入口以 ``slot_token`` 之名再导出，便于
``tests/pb_f13_slot_token.py`` 与外部脚本按名称引用。
"""
from __future__ import annotations

from backend import mutex, policy, slot_flow, store
from backend.relocate_flow import create_relocation, list_relocations
from backend.slot_flow import (
    SlotContention,
    claim_slot_token,
    create_slot,
    ensure_seed_slots,
    get_slot,
    get_token,
    get_token_by_code,
    list_slots,
    list_tokens,
    release_slot,
    release_token,
    resolve_slot,
    slot_board,
)

LOCK_FAMILY = mutex.LOCK_FAMILY


def lock_name(slot_code: str) -> str:
    """锁名「仓格占用牌:<slot_code>」。"""
    return mutex.slot_lock_name(slot_code)


def run_double_request_race(
    db_path,
    *,
    slot_code: str,
    actor_a: str = "night",
    actor_b: str = "briquer",
    request_a: str = "RD-RACE-A",
    request_b: str = "RD-RACE-B",
) -> dict:
    """夹具「双请求同格双占」的可复用并发执行器（两条连接 + Barrier）。

    返回每个请求的裁决结果与落库审计，供测试与脚本共用。
    """
    import threading
    from pathlib import Path

    path = Path(db_path)
    conn0 = store.bootstrap(path)
    slot = create_slot(conn0, slot_code=slot_code, actor="race-helper", cap_tons=500)
    slot_id = slot["id"]
    conn0.close()

    barrier = threading.Barrier(2)
    outcomes: dict[str, dict] = {}

    def worker(key: str, actor: str, request_code: str) -> None:
        conn = store.open_db(path)
        try:
            barrier.wait(timeout=10)
            try:
                tok = claim_slot_token(
                    conn, request_code=request_code, actor=actor, slot_id=slot_id
                )
                outcomes[key] = {"won": True, "actor": actor, "request_code": request_code, "token": tok}
            except SlotContention as e:
                outcomes[key] = {"won": False, "actor": actor, "request_code": request_code, "error": str(e)}
        finally:
            conn.close()

    threads = [
        threading.Thread(target=worker, args=("A", actor_a, request_a)),
        threading.Thread(target=worker, args=("B", actor_b, request_b)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    audit = store.open_db(path)
    formal = store.fetchall(
        audit,
        "SELECT token_code, request_code, actor, status FROM slot_tokens "
        "WHERE slot_id=? AND status='正式'",
        (slot_id,),
    )
    holders = store.fetchall(
        audit,
        "SELECT lock_name, holder, generation FROM mutex_holders WHERE lock_name=?",
        (lock_name(slot_code),),
    )
    traces = store.fetchall(
        audit,
        "SELECT actor, outcome FROM mutex_traces WHERE lock_name=? ORDER BY id",
        (lock_name(slot_code),),
    )
    audit.close()
    return {
        "slot_id": slot_id,
        "lock_name": lock_name(slot_code),
        "outcomes": outcomes,
        "formal": formal,
        "holders": holders,
        "traces": traces,
    }


__all__ = [
    "LOCK_FAMILY",
    "SlotContention",
    "lock_name",
    "run_double_request_race",
    "claim_slot_token",
    "create_slot",
    "create_relocation",
    "ensure_seed_slots",
    "get_slot",
    "get_token",
    "get_token_by_code",
    "list_slots",
    "list_tokens",
    "list_relocations",
    "release_slot",
    "release_token",
    "resolve_slot",
    "slot_board",
    "mutex",
    "policy",
    "store",
]
