"""f13 仓格占用服务 + 倒垛协同服务（仓管夜班 · 双请求抢倒同一仓格占用牌）。

裁决口径（唯一落库裁决 = 甲）：
- 两个倒垛请求同抢一个仓格时，``slot_tokens`` 正式占用写入与
  ``mutex_holders`` 占有锁（锁名 ``仓格占用牌:<slot_code>``）在同一事务、
  同一 ``BEGIN IMMEDIATE`` 写锁内共提交。
- 胜方落一枚正式戳（``status='正式'``，部分唯一索引
  ``ux_slot_token_active`` 保证每格至多一枚）与一条 ``won`` 痕迹。
- 败方在裁决闸口 / 唯一索引处落败，整笔事务回滚，正式占用零新增；
  仅由锁争用服务在独立短事务里补一条 ``lost`` 争用痕。
- 占用页与垛场页只投影 ``status='正式'`` 的戳，争用痕 / 草案 / 旧牌
  绝不会把败方刷成“已占”。
"""
from __future__ import annotations

import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from backend import mutex, policy, store
from backend.policy import PolicyError

# 进程内裁决闸：FastAPI 共享单连接时，保证临界区不被线程交错；
# 跨进程 / 多连接的最终正确性由 SQLite 写锁 + 部分唯一索引保证。
_CLAIM_GATE = threading.Lock()


class SlotContention(PolicyError):
    """同格占用牌裁决落败（API 层映射 409）。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------- 仓格 ----------------

def ensure_seed_slots(conn) -> None:
    """把参照册里的标准仓格补进库（库路径不变，只增表增行）。"""
    from backend.domain_ref import YARD_SLOT_REGISTRY

    now = _now_iso()
    for s in YARD_SLOT_REGISTRY:
        conn.execute(
            """INSERT OR IGNORE INTO yard_slots(
                 slot_code, yard_slot, slot_name, yard_zone, cap_tons, status, note, created_at
               ) VALUES (?,?,?,?,?,'空闲','',?)""",
            (
                s["slot_code"],
                s.get("yard_slot", ""),
                s.get("slot_name", ""),
                s.get("yard_zone", "夜班垛场"),
                float(s.get("cap_tons", 0) or 0),
                now,
            ),
        )
    conn.commit()


def resolve_slot(
    conn,
    *,
    slot_id: int | None = None,
    slot_code: str | None = None,
    slot: str | None = None,
) -> dict | None:
    """按 id / 仓格编号 / 场位名（yard_slot 或 slot_name）灵活定位仓格。

    路径参数 ``{slot_ref}`` 可能是数字主键或编号，纯数字引用优先按 id 解析。
    """
    if slot_id is not None:
        row = store.fetchone(conn, "SELECT * FROM yard_slots WHERE id=?", (int(slot_id),))
        if row:
            return row
    for ref in (slot_code, slot):
        if not ref:
            continue
        ref_s = str(ref)
        if ref_s.isdigit():
            row = store.fetchone(conn, "SELECT * FROM yard_slots WHERE id=?", (int(ref_s),))
            if row:
                return row
        row = store.fetchone(conn, "SELECT * FROM yard_slots WHERE slot_code=?", (ref_s,))
        if row:
            return row
        row = store.fetchone(
            conn,
            "SELECT * FROM yard_slots WHERE yard_slot=? OR slot_name=?",
            (ref_s, ref_s),
        )
        if row:
            return row
    return None


def create_slot(
    conn,
    *,
    slot_code: str,
    yard_slot: str = "",
    slot_name: str = "",
    yard_zone: str = "夜班垛场",
    cap_tons: float = 0,
    note: str = "",
    actor: str = "",
) -> dict:
    if not str(slot_code or "").strip():
        raise PolicyError("仓格编号必填")
    if store.fetchone(conn, "SELECT id FROM yard_slots WHERE slot_code=?", (slot_code,)):
        raise PolicyError(f"仓格 {slot_code} 已存在")
    now = _now_iso()
    cur = conn.execute(
        """INSERT INTO yard_slots(slot_code, yard_slot, slot_name, yard_zone, cap_tons,
             status, note, created_at)
           VALUES (?,?,?,?,?,'空闲',?,?)""",
        (
            slot_code,
            yard_slot or slot_code,
            slot_name or slot_code,
            yard_zone or "夜班垛场",
            float(cap_tons or 0),
            note or "",
            now,
        ),
    )
    sid = cur.lastrowid
    store.write_journal(conn, actor or "system", "slot.create", f"slot:{sid}",
                        {"slot_code": slot_code})
    conn.commit()
    return get_slot(conn, sid)


def get_slot(conn, slot_id: int) -> dict | None:
    return store.fetchone(conn, "SELECT * FROM yard_slots WHERE id=?", (slot_id,))


def list_slots(conn) -> list[dict]:
    """仓格列表 + 当前唯一正式占用戳投影（占用页 / 垛场页的唯一已占口径）。"""
    rows = store.fetchall(
        conn,
        """
        SELECT s.*,
               t.token_code   AS active_token_code,
               t.request_code AS active_request_code,
               t.actor        AS active_actor,
               t.stamped_at   AS active_stamped_at,
               t.stack_code   AS active_stack_code,
               t.id           AS active_token_id
        FROM yard_slots s
        LEFT JOIN slot_tokens t
          ON t.slot_id = s.id AND t.status = '正式'
        ORDER BY s.id
        """,
    )
    for r in rows:
        r["lock_name"] = mutex.slot_lock_name(r["slot_code"])
        r["occupied"] = bool(r.get("active_token_code"))
    return rows


# ---------------- 占用牌（正式戳） ----------------

def get_token(conn, token_id: int) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT t.*, s.yard_slot AS yard_slot, s.slot_name AS slot_name
        FROM slot_tokens t JOIN yard_slots s ON s.id = t.slot_id
        WHERE t.id=?
        """,
        (token_id,),
    )


def get_token_by_code(conn, token_code: str) -> dict | None:
    return store.fetchone(
        conn,
        """
        SELECT t.*, s.yard_slot AS yard_slot, s.slot_name AS slot_name
        FROM slot_tokens t JOIN yard_slots s ON s.id = t.slot_id
        WHERE t.token_code=?
        """,
        (token_code,),
    )


def list_tokens(conn, *, slot_id: int | None = None, active_only: bool = False) -> list[dict]:
    sql = """
        SELECT t.*, s.yard_slot AS yard_slot, s.slot_name AS slot_name
        FROM slot_tokens t JOIN yard_slots s ON s.id = t.slot_id
        """
    where, args = [], []
    if slot_id is not None:
        where.append("t.slot_id=?")
        args.append(int(slot_id))
    if active_only:
        where.append("t.status='正式'")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY t.id DESC"
    return store.fetchall(conn, sql, tuple(args))


def resolve_stack(conn, *, stack_id: int | None = None, stack_code: str = "") -> dict | None:
    if stack_id is not None:
        row = store.fetchone(conn, "SELECT * FROM stack_pallets WHERE id=?", (int(stack_id),))
        if row:
            return row
    if stack_code:
        return store.fetchone(conn, "SELECT * FROM stack_pallets WHERE stack_code=?", (str(stack_code),))
    return None


def claim_slot_token(
    conn,
    *,
    request_code: str,
    actor: str,
    slot_id: int | None = None,
    slot_code: str | None = None,
    slot: str | None = None,
    stack_id: int | None = None,
    stack_code: str = "",
    note: str = "",
) -> dict:
    """双请求抢倒同一仓格的唯一裁决入口（甲：共提交 / 败方整笔回滚）。"""
    request_code = str(request_code or "").strip()
    actor = str(actor or "").strip()
    if not request_code:
        raise PolicyError("占用请求号必填")
    if not actor:
        raise PolicyError("工号缺失，禁止发牌")

    slot = resolve_slot(conn, slot_id=slot_id, slot_code=slot_code, slot=slot)
    policy.assert_slot_claimable(slot)  # 仓格不存在 → LookupError(404)

    # 同请求号重试幂等：已发牌则原样返回，不产生第二枚戳。
    dup = store.fetchone(
        conn,
        "SELECT id FROM slot_tokens WHERE slot_id=? AND request_code=?",
        (slot["id"], request_code),
    )
    if dup:
        view = dict(get_token(conn, dup["id"]))
        view["lock_name"] = mutex.slot_lock_name(slot["slot_code"])
        view["idempotent"] = True
        return view

    stack = None
    if stack_id is not None or stack_code:
        stack = resolve_stack(conn, stack_id=stack_id, stack_code=stack_code)
        if not stack:
            raise LookupError("待倒垛不存在（假垛不得挂占用牌）")

    lock_name = mutex.slot_lock_name(slot["slot_code"])
    token_code = f"ZP-{slot['slot_code']}-{secrets.token_hex(4)}"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    lock_info: dict = {}

    with _CLAIM_GATE:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            # 调用方已开事务时沿用之（新链路每请求独立临界区，不会走到）。
            pass
        try:
            # 裁决闸 1：事务内复查同格正式戳（与部分唯一索引双保险）。
            existing = store.fetchone(
                conn,
                "SELECT * FROM slot_tokens WHERE slot_id=? AND status='正式'",
                (slot["id"],),
            )
            try:
                policy.assert_single_formal_stamp(
                    existing,
                    slot["slot_code"],
                    {"request_code": request_code, "actor": actor},
                )
            except PolicyError as pe:
                raise SlotContention(str(pe)) from pe

            # 裁决闸 2：占有锁与占用写入同事务原子取得（锁名「仓格占用牌」）。
            lock_info = mutex.claim_holder_in_tx(
                conn, lock_name, actor, ttl_seconds=3600, now=now
            )

            cur = conn.execute(
                """INSERT INTO slot_tokens(
                     token_code, slot_id, slot_code, request_code, stack_id, stack_code,
                     actor, status, stamped_at, released_at, note)
                   VALUES (?,?,?,?,?,?,?,'正式',?,'',?)""",
                (
                    token_code,
                    slot["id"],
                    slot["slot_code"],
                    request_code,
                    stack["id"] if stack else None,
                    stack["stack_code"] if stack else (stack_code or ""),
                    actor,
                    now_iso,
                    note or "",
                ),
            )
            token_id = cur.lastrowid
            conn.execute(
                "UPDATE yard_slots SET status='已占' WHERE id=?", (slot["id"],)
            )
            mutex.append_trace(conn, lock_name, actor, "won", now_iso)
            store.write_journal(
                conn,
                actor,
                "slot.token",
                f"slot_token:{token_id}",
                {
                    "slot_code": slot["slot_code"],
                    "request_code": request_code,
                    "token_code": token_code,
                    "lock_name": lock_name,
                },
            )
            conn.commit()
        except SlotContention:
            # 败方整笔回滚：正式占用 / 占锁 / won 痕全部不落。
            conn.rollback()
            mutex.record_loss(conn, lock_name, actor)
            raise
        except sqlite3.IntegrityError as e:
            # 部分唯一索引兜底（跨进程 / 绕过闸口）：双枚正式戳不可能落库。
            conn.rollback()
            mutex.record_loss(conn, lock_name, actor)
            raise SlotContention(
                f"仓格 {slot['slot_code']} 占用牌裁决冲突，败方整笔回滚、正式占用零新增：{e}"
            ) from e
        except Exception:
            conn.rollback()
            raise

    view = dict(get_token(conn, token_id))
    view["lock_name"] = lock_name
    view["lock"] = lock_info
    view["slot"] = dict(slot)
    view["idempotent"] = False
    return view


def release_token(conn, token_code: str, actor: str) -> dict:
    """归还占用牌：正式戳置为已释放、删占有锁、仓格回空闲。"""
    token = get_token_by_code(conn, token_code)
    if not token:
        raise LookupError("占用牌不存在")
    now = _now_iso()
    if token.get("status") == "正式":
        conn.execute(
            "UPDATE slot_tokens SET status='已释放', released_at=? WHERE id=?",
            (now, token["id"]),
        )
        conn.execute("UPDATE yard_slots SET status='空闲' WHERE id=?", (token["slot_id"],))
        conn.execute(
            "DELETE FROM mutex_holders WHERE lock_name=?",
            (mutex.slot_lock_name(token["slot_code"]),),
        )
        store.write_journal(
            conn, actor, "slot.release", f"slot_token:{token['id']}",
            {"token_code": token_code, "slot_code": token["slot_code"]},
        )
        conn.commit()
    return dict(get_token_by_code(conn, token_code))


def release_slot(conn, slot_ref: str, actor: str) -> dict:
    slot = resolve_slot(conn, slot_code=slot_ref, slot=slot_ref)
    if not slot:
        raise LookupError("仓格不存在")
    active = store.fetchone(
        conn,
        "SELECT * FROM slot_tokens WHERE slot_id=? AND status='正式' ORDER BY id DESC LIMIT 1",
        (slot["id"],),
    )
    if not active:
        conn.execute(
            "DELETE FROM mutex_holders WHERE lock_name=?",
            (mutex.slot_lock_name(slot["slot_code"]),),
        )
        conn.execute("UPDATE yard_slots SET status='空闲' WHERE id=?", (slot["id"],))
        conn.commit()
        return {"slot_code": slot["slot_code"], "released": False}
    tok = release_token(conn, active["token_code"], actor)
    return {"slot_code": slot["slot_code"], "released": True, "token": tok}


# 倒垛协同已拆到 backend.relocate_flow；以下三个名字通过 PEP 562 惰性再导出，
# 兼容 ``slot_flow.create_relocation`` 等旧引用，且避免模块导入期循环。
_RELOCATE_NAMES = ("create_relocation", "list_relocations", "get_relocation")


def __getattr__(name: str):
    if name in _RELOCATE_NAMES:
        from backend import relocate_flow

        return getattr(relocate_flow, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------------- 看板 ----------------

def slot_board(conn) -> dict:
    from backend.relocate_flow import list_relocations

    slots = list_slots(conn)
    occupied = [s for s in slots if s.get("occupied")]
    return {
        "slot_count": len(slots),
        "occupied_count": len(occupied),
        "free_count": len(slots) - len(occupied),
        "formal_token_count": len(list_tokens(conn, active_only=True)),
        "slots": slots,
        "contests": store.fetchall(
            conn,
            "SELECT * FROM mutex_traces WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 50",
            (mutex.LOCK_FAMILY + ":%",),
        ),
        "relocation_recent": list_relocations(conn)[:10],
    }
