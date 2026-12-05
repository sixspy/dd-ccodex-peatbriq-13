"""压砖结批 / 热值出证 / 仓格占用牌写口互斥与争用痕迹。

f13 联改要点：
- 锁名族 ``仓格占用牌``，每仓格一把 ``仓格占用牌:<slot_code>``。
- 占锁裁决必须原子：活锁被他人持有时，败方只落 ``lost`` 争用痕，
  绝不覆盖持锁行、绝不返回成功（杜绝“占用牌双成”）。
- 仓格占用服务在同一事务内调用 :func:`claim_holder_in_tx`，
  使“占用写入 + 占有锁”共提交（甲裁决）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from backend import store

LOCK_FAMILY = "仓格占用牌"


class MutexBusy(Exception):
    """活锁已被其他占有者持有（事务内原子裁决落败）。"""

    def __init__(self, lock_name: str, holder: str, *, expires_at: str = ""):
        self.lock_name = lock_name
        self.holder = holder
        self.expires_at = expires_at
        super().__init__(f"锁 {lock_name} 已被 {holder} 占有")


def slot_lock_name(slot_code: str) -> str:
    """仓格占用牌的锁名：锁族 + 仓格编号。"""
    return f"{LOCK_FAMILY}:{slot_code}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _alive(held: dict | None, now: datetime) -> bool:
    if not held:
        return False
    exp = held.get("expires_at")
    if not exp:
        return True
    try:
        return datetime.fromisoformat(exp) > now
    except ValueError:
        return True


def append_trace(conn, lock_name: str, actor: str, outcome: str, created_at: str | None = None) -> None:
    """在调用方事务内追加一条争用痕迹（不提交）。"""
    conn.execute(
        "INSERT INTO mutex_traces(lock_name, actor, outcome, created_at) VALUES (?,?,?,?)",
        (lock_name, actor, outcome, created_at or _now_iso()),
    )


def record_loss(conn, lock_name: str, actor: str, *, reason: str = "") -> dict:
    """败方争用痕单独落库（独立短事务），保证主业务整笔回滚后痕迹仍在。"""
    now = _now_iso()
    append_trace(conn, lock_name, actor, "lost", now)
    if reason:
        # reason 不进表结构，借 event_journal 之外不留列；仅返回供调用方组装消息。
        pass
    conn.commit()
    return {"lock_name": lock_name, "actor": actor, "outcome": "lost", "created_at": now}


def claim_holder_in_tx(
    conn,
    lock_name: str,
    holder: str,
    *,
    ttl_seconds: int = 120,
    now: datetime | None = None,
) -> dict:
    """在调用方已开启的事务内原子占锁。

    - 无持锁行 / 锁已过期 / 同一占有者重入：写入（或续期）持锁行，返回占锁信息。
    - 活锁属于其他占有者：抛 :class:`MutexBusy`，调用方应回滚整笔裁决。
    本函数不提交，占用写入与占锁由调用方共提交。
    """
    now = now or datetime.now(timezone.utc)
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if held and _alive(held, now) and held["holder"] != holder:
        raise MutexBusy(lock_name, held["holder"], expires_at=held.get("expires_at") or "")
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    gen = (int(held["generation"]) + 1) if held else 1
    conn.execute(
        """
        INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
        VALUES (?,?,?,?)
        ON CONFLICT(lock_name) DO UPDATE SET
          holder=excluded.holder,
          generation=excluded.generation,
          expires_at=excluded.expires_at
        """,
        (lock_name, holder, gen, expires),
    )
    return {"lock_name": lock_name, "holder": holder, "generation": gen, "expires_at": expires}


def acquire(conn, lock_name: str, actor: str, ttl_seconds: int = 120) -> dict:
    """独立短事务的互斥获取（结批 / 出证等既有写口使用）。

    用 ``BEGIN IMMEDIATE`` 把“查活锁 → 占锁”压成原子裁决；
    并发下败方得到 409 与一条 ``lost`` 痕迹，不会双成。
    """
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(seconds=ttl_seconds)).isoformat()
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        # 调用方事务已开启时退化为事务内原语（由调用方负责提交/回滚）。
        info = claim_holder_in_tx(conn, lock_name, actor, ttl_seconds=ttl_seconds, now=now)
        append_trace(conn, lock_name, actor, "won", now.isoformat())
        return info

    try:
        held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
        if held and _alive(held, now) and held["holder"] != actor:
            conn.rollback()
            record_loss(conn, lock_name, actor)
            raise HTTPException(status_code=409, detail=f"互斥锁被占用：{lock_name}（持有方 {held['holder']}）")
        gen = (int(held["generation"]) + 1) if held else 1
        conn.execute(
            """
            INSERT INTO mutex_holders(lock_name, holder, generation, expires_at)
            VALUES (?,?,?,?)
            ON CONFLICT(lock_name) DO UPDATE SET
              holder=excluded.holder,
              generation=excluded.generation,
              expires_at=excluded.expires_at
            """,
            (lock_name, actor, gen, expires),
        )
        append_trace(conn, lock_name, actor, "won", now.isoformat())
        conn.commit()
        return {"lock_name": lock_name, "holder": actor, "generation": gen, "expires_at": expires}
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise


def release(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held:
        return {"ok": True}
    if held["holder"] != actor:
        raise HTTPException(status_code=403, detail="非持锁人")
    conn.execute("DELETE FROM mutex_holders WHERE lock_name=?", (lock_name,))
    conn.commit()
    return {"ok": True}


def require_holder(conn, lock_name: str, actor: str) -> dict:
    held = store.fetchone(conn, "SELECT * FROM mutex_holders WHERE lock_name=?", (lock_name,))
    if not held or held["holder"] != actor:
        raise HTTPException(status_code=409, detail="未持锁不得写正式行")
    return held


def list_state(conn) -> dict:
    return {
        "holders": store.fetchall(conn, "SELECT * FROM mutex_holders ORDER BY lock_name"),
        "traces": store.fetchall(
            conn, "SELECT * FROM mutex_traces ORDER BY id DESC LIMIT 80"
        ),
        "family": LOCK_FAMILY,
    }
