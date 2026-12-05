"""f13 倒垛协同服务（仓管夜班 · 凭仓格占用牌挪垛）。

职责：把一垛从原场位倒到目标仓格。落账前过四道策略闸：
1. 垛真实存在（假垛 → LookupError 404）；
2. 目标仓格真实存在（假仓格 → 404）；
3. 占用牌为已发放的正式牌且与目标仓格一致（假牌 / 旧牌 / 跨格牌 → PolicyError 400）；
4. 有存量吨的垛须有合格正式热值证链（无证只可影子轨迹，本正式倒垛拒绝）。

裁决发牌在 :mod:`backend.slot_flow`（仓格占用服务），锁争用在 :mod:`backend.mutex`，
规则在 :mod:`backend.policy`；本模块只做倒垛协同与 ``stack_relocations`` 台账。
"""
from __future__ import annotations

from datetime import datetime, timezone

from backend import policy, store
from backend.policy import PolicyError
from backend.slot_flow import get_token_by_code, resolve_slot, resolve_stack


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_relocations(conn) -> list[dict]:
    return store.fetchall(
        conn,
        """
        SELECT r.*, st.yard_slot AS current_yard_slot
        FROM stack_relocations r
        LEFT JOIN stack_pallets st ON st.id = r.stack_id
        ORDER BY r.id DESC
        """,
    )


def get_relocation(conn, rel_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM stack_relocations WHERE id=?", (rel_id,))


def formal_chain_count(conn, stack_id: int) -> int:
    row = store.fetchone(
        conn,
        """
        SELECT COUNT(*) AS n
        FROM stack_intakes i
        JOIN calorific_certs c ON c.id = i.cert_id
        WHERE i.stack_id=? AND i.is_shadow=0
          AND c.is_shadow=0 AND c.status='正式'
        """,
        (stack_id,),
    )
    return int(row["n"] if row else 0)


def create_relocation(
    conn,
    *,
    relocate_code: str,
    actor: str,
    stack_id: int | None = None,
    stack_code: str = "",
    slot_id: int | None = None,
    slot_code: str | None = None,
    slot: str | None = None,
    token_code: str = "",
    note: str = "",
) -> dict:
    """倒垛协同：验假垛、验仓格、验占用牌、验证证链，全部通过才挪垛落账。"""
    relocate_code = str(relocate_code or "").strip()
    if not relocate_code:
        raise PolicyError("倒垛单号必填")
    if store.fetchone(
        conn, "SELECT id FROM stack_relocations WHERE relocate_code=?", (relocate_code,)
    ):
        raise PolicyError(f"倒垛单 {relocate_code} 已存在")

    stack = resolve_stack(conn, stack_id=stack_id, stack_code=stack_code)
    policy.assert_stack_relocatable(stack)  # 假垛 → LookupError(404)

    target = resolve_slot(conn, slot_id=slot_id, slot_code=slot_code, slot=slot)
    policy.assert_slot_claimable(target)  # 假仓格 → 404

    if token_code:
        token = get_token_by_code(conn, str(token_code).strip())
    else:
        token = store.fetchone(
            conn,
            "SELECT * FROM slot_tokens WHERE slot_id=? AND status='正式' ORDER BY id DESC LIMIT 1",
            (target["id"],),
        )
    # 假牌 / 已释放牌 / 跨格牌 → PolicyError(400)，假牌已发不得倒垛。
    policy.assert_slot_token_valid(token, target)

    # 策略闸：有存量吨的垛须有合格正式热值证链（冬储倒垛手册口径）。
    policy.assert_stack_cert_chain(stack, formal_chain_count(conn, stack["id"]))

    now = _now_iso()
    from_slot = stack.get("yard_slot") or ""
    tons_moved = float(stack.get("remain_tons", 0) or 0)
    cur = conn.execute(
        """INSERT INTO stack_relocations(
             relocate_code, stack_id, stack_code, from_slot_code, to_slot_id, to_slot_code,
             token_code, tons_moved, status, actor, created_at)
           VALUES (?,?,?,?,?,?,?,?, '正式', ?, ?)""",
        (
            relocate_code,
            stack["id"],
            stack["stack_code"],
            from_slot,
            target["id"],
            target["slot_code"],
            token["token_code"],
            tons_moved,
            actor,
            now,
        ),
    )
    rid = cur.lastrowid
    # 垛物理挪到目标仓格对应的场位词表；仓格保持已占（牌仍有效）。
    conn.execute(
        "UPDATE stack_pallets SET yard_slot=?, updated_at=? WHERE id=?",
        (target.get("yard_slot") or target["slot_code"], now, stack["id"]),
    )
    conn.execute("UPDATE yard_slots SET status='已占' WHERE id=?", (target["id"],))
    store.write_journal(
        conn,
        actor,
        "slot.relocate",
        f"relocation:{rid}",
        {
            "relocate_code": relocate_code,
            "stack_code": stack["stack_code"],
            "from": from_slot,
            "to": target["slot_code"],
            "token_code": token["token_code"],
        },
    )
    conn.commit()
    return dict(get_relocation(conn, rid))
