"""泥炭压砖结批与热值出证业务规则。"""
from __future__ import annotations


class PolicyError(Exception):
    pass


CERT_GRADES = ("优燃", "合格", "次品", "拒收")


def assert_pit_cleared(pit: dict) -> None:
    if not pit.get("cleared"):
        raise PolicyError("采掘塘未核清湿吨，禁止挂晾晒单")


def assert_rack_closed(rack: dict) -> None:
    if not rack.get("closed"):
        raise PolicyError("晾晒架次未收杆，禁止接入压砖机次")


def assert_shift_batched(shift: dict) -> None:
    if not shift.get("batched"):
        raise PolicyError("压砖机次未结批，禁止出具正式热值证")


def assert_formal_cert(cert: dict) -> None:
    if cert.get("is_shadow") or cert.get("status") != "正式":
        raise PolicyError("须绑定正式合格热值证方可发运扣垛吨")
    if cert.get("grade") in ("次品", "拒收"):
        raise PolicyError("热值证未达合格档，禁止发运扣垛")


def assert_stack_has_tons(stack: dict, need: float) -> None:
    tons = float(stack.get("remain_tons", 0))
    if tons + 1e-9 < need:
        raise PolicyError("垛余吨不足，无法发运扣减")


# ---------- f13 仓格占用牌 / 倒垛协同闸口 ----------

SLOT_LOCK_FAMILY = "仓格占用牌"


def assert_slot_claimable(slot: dict | None) -> None:
    if not slot:
        raise LookupError("仓格不存在")


def assert_slot_token_valid(token: dict | None, slot: dict) -> None:
    """倒垛前验牌：牌必须真实发放、处于正式状态且与目标仓格一致。

    伪造牌号、已释放牌、张冠李戴的牌一律拒绝（假牌已发不得放行倒垛）。
    """
    if not token:
        raise PolicyError("仓格占用牌无效或未发放，禁止倒垛")
    if token.get("status") != "正式":
        raise PolicyError("仓格占用牌已释放，禁止凭旧牌倒垛")
    if int(token.get("slot_id") or 0) != int(slot["id"]):
        raise PolicyError("占用牌与目标仓格不一致，禁止跨格倒垛")


def assert_stack_relocatable(stack: dict | None) -> None:
    if not stack:
        raise LookupError("待倒垛不存在（假垛禁止倒垛）")


def assert_stack_cert_chain(stack: dict, formal_chain: int) -> None:
    """有存量吨的垛倒垛须先核对合格正式热值证链；无证只允许影子轨迹。"""
    if float(stack.get("remain_tons", 0)) > 0 and int(formal_chain or 0) <= 0:
        raise PolicyError("该垛无合格正式热值证链，禁止正式倒垛，仅可记影子轨迹")


def assert_single_formal_stamp(existing: dict | None, slot_code: str, winner: dict) -> None:
    """裁决落库前的最后闸口：同格已有正式戳即判败，禁止双枚正式戳。"""
    if existing and existing.get("status") == "正式":
        raise PolicyError(
            f"仓格 {slot_code} 已有正式占用牌 {existing.get('token_code')} "
            f"（请求 {existing.get('request_code')} / 工号 {existing.get('actor')}），"
            f"请求 {winner.get('request_code')} 裁决落败，禁止双枚正式戳"
        )


def grade_from_mj(mj_per_kg: float, moisture_pct: float) -> str:
    if mj_per_kg >= 19.5 and moisture_pct <= 22.0:
        return "优燃"
    if mj_per_kg >= 17.5 and moisture_pct <= 25.0:
        return "合格"
    if mj_per_kg >= 15.0:
        return "次品"
    return "拒收"


def handbook_blocks() -> list[dict]:
    from backend.domain_ref import HANDBOOK_APPEND

    base = [
        {
            "title": "湿基采掘",
            "body": "采掘塘核清湿吨并盖章后，才允许开晾晒架次。未清塘的湿吨不得写入晾晒含水采集。",
        },
        {
            "title": "晾晒含水",
            "body": "晾晒架次收杆后锁定含水曲线。快测仪未联机时允许手工录入，但须留痕。",
        },
        {
            "title": "机次结批",
            "body": "压砖机次结批戳记后，才允许出正式热值证。影子证仅供试算，不得用于垛入库或发运。",
        },
        {
            "title": "垛码发运",
            "body": "垛入库须绑合格正式热值证。发运扣吨同时减少垛余吨与发运配额，禁止无证扣吨。",
        },
        {
            "title": "争用",
            "body": "同一机次的结批与热值写口互斥。落败工班只记痕迹，不得覆盖正式证。",
        },
        {
            "title": "仓格占用牌（夜班 f13）",
            "body": "两请求同抢一个仓格时，占用写入与「仓格占用牌」占有锁共提交，只裁一枚正式戳：胜方发牌落账，败方整笔回滚、只留争用痕。禁止双枚正式戳，占用页只认正式戳投影已占；伪造牌号与不存在的假垛一律不得倒垛。",
        },
    ]
    return base + list(HANDBOOK_APPEND)


DOMAIN_BLURB = """
泥炭压砖燃料台贯通湿基采掘登记、晾晒含水采集、压砖机次结批、热值检定出证、垛码入库与发运扣垛吨。
业务强调机次结批与正式热值证的先后不变量；外置氧弹热量计与含水快测仪保持空桩可联。
""".strip()