"""peatbriq · 泥炭压砖燃料台入口。"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import (
    calorific_flow,
    calorimeter_stub,
    cut_flow,
    dry_flow,
    identity,
    moisture_stub,
    mutex,
    peat_rules,
    policy,
    press_batch_flow,
    relocate_flow,
    ship_flow,
    slot_flow,
    stack_flow,
    store,
)
from backend import domain_ref

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"

app = FastAPI(title="peatbriq", version="1.0.0")
_CONN = None


def db():
    global _CONN
    if _CONN is None:
        _CONN = store.bootstrap()
        identity.ensure_demo_staff(_CONN)
        identity.ensure_night_keeper(_CONN)
        calorimeter_stub.ensure(_CONN)
        moisture_stub.ensure(_CONN)
        slot_flow.ensure_seed_slots(_CONN)
        _CONN.commit()
    return _CONN


@app.on_event("startup")
def _startup():
    db()


def actor_from(authorization: str | None, *, write: bool = False) -> dict:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    try:
        return identity.require(token, write=write)
    except PermissionError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e


def map_err(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, slot_flow.SlotContention):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, policy.PolicyError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, HTTPException):
        return exc
    return HTTPException(status_code=500, detail=str(exc))


class LoginBody(BaseModel):
    login_name: str
    password: str


@app.post("/api/login")
def api_login(body: LoginBody):
    try:
        return identity.login(db(), body.login_name, body.password)
    except PermissionError as e:
        raise HTTPException(status_code=401, detail=str(e)) from e


@app.get("/api/me")
def api_me(authorization: str | None = Header(default=None)):
    return actor_from(authorization)


@app.get("/api/meta")
def api_meta():
    return {
        "product": "peatbriq",
        "domain": "其它垂类",
        "sub": "泥炭·压砖结批与热值检定发运",
        "blurb": policy.DOMAIN_BLURB,
        "handbook": policy.handbook_blocks(),
        "fuel_bands": peat_rules.list_fuel_bands(),
        "cut_zones": list(domain_ref.CUT_ZONES),
        "trace_chain": domain_ref.traceability_chain(),
    }


class GradeExplainBody(BaseModel):
    mj_per_kg: float
    moisture_pct: float


@app.post("/api/grade/explain")
def api_grade_explain(body: GradeExplainBody, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return peat_rules.explain_grade(body.mj_per_kg, body.moisture_pct)


@app.get("/api/dashboard")
def api_dashboard(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    conn = db()
    return {
        "cut": cut_flow.cut_board(conn),
        "dry": dry_flow.dry_board(conn),
        "press": press_batch_flow.press_board(conn),
        "calorific": calorific_flow.calorific_board(conn),
        "stack": stack_flow.stack_board(conn),
        "slot": slot_flow.slot_board(conn),
        "ship": ship_flow.ship_board(conn),
        "calorimeter": calorimeter_stub.get_state(conn),
        "moisture_meter": moisture_stub.get_state(conn),
    }


@app.get("/api/journal")
def api_journal(
    authorization: str | None = Header(default=None),
    limit: int = Query(60, ge=1, le=200),
):
    actor_from(authorization)
    return store.fetchall(
        db(),
        "SELECT * FROM event_journal ORDER BY id DESC LIMIT ?",
        (limit,),
    )


@app.get("/api/ref/zones")
def api_ref_zones(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return domain_ref.zone_glossary()


@app.get("/api/ref/machines")
def api_ref_machines(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return domain_ref.machine_registry()


@app.get("/api/ref/berths")
def api_ref_berths(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return domain_ref.berth_limits()


@app.get("/api/ref/stacks")
def api_ref_stack_caps(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return domain_ref.stack_capacity()


@app.get("/api/mutex")
def api_mutex(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return mutex.list_state(db())


# ---------- cut ----------
class PitBody(BaseModel):
    pit_code: str
    zone_name: str
    wet_reserve_t: float
    note: str = ""


class LedgerBody(BaseModel):
    ledger_code: str
    pit_id: int
    wet_tons: float
    fibre_grade: str = "混合"


@app.get("/api/pits")
def api_pits(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return cut_flow.list_pits(db())


@app.post("/api/pits")
def api_create_pit(body: PitBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cut_flow.create_pit(
            db(),
            pit_code=body.pit_code,
            zone_name=body.zone_name,
            wet_reserve_t=body.wet_reserve_t,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/pits/{pit_id}/clear")
def api_clear_pit(pit_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cut_flow.clear_pit(db(), pit_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/ledgers")
def api_ledgers(
    authorization: str | None = Header(default=None),
    pit_id: int | None = None,
):
    actor_from(authorization)
    return cut_flow.list_ledgers(db(), pit_id)


@app.post("/api/ledgers")
def api_register_cut(body: LedgerBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return cut_flow.register_cut(
            db(),
            ledger_code=body.ledger_code,
            pit_id=body.pit_id,
            wet_tons=body.wet_tons,
            fibre_grade=body.fibre_grade,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- dry ----------
class RackBody(BaseModel):
    rack_code: str
    drying_mode: str = "露天条架"
    ledger_ids: list[int] = Field(default_factory=list)
    note: str = ""


class MoistureBody(BaseModel):
    rack_id: int
    moisture_pct: float | None = None
    use_stub: bool = False


@app.get("/api/racks")
def api_racks(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return dry_flow.list_racks(db())


@app.get("/api/racks/{rack_id}")
def api_rack(rack_id: int, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    row = dry_flow.get_rack(db(), rack_id)
    if not row:
        raise HTTPException(status_code=404, detail="晾晒架不存在")
    row = dict(row)
    row["links"] = dry_flow.rack_links(db(), rack_id)
    row["readings"] = dry_flow.list_readings(db(), rack_id)
    return row


@app.post("/api/racks")
def api_open_rack(body: RackBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return dry_flow.open_rack(
            db(),
            rack_code=body.rack_code,
            drying_mode=body.drying_mode,
            ledger_ids=body.ledger_ids,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/dry-readings")
def api_moisture(body: MoistureBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return dry_flow.capture_moisture(
            db(),
            rack_id=body.rack_id,
            moisture_pct=body.moisture_pct,
            use_stub=body.use_stub,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/racks/{rack_id}/close")
def api_close_rack(rack_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return dry_flow.close_rack(db(), rack_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


# ---------- press ----------
class ShiftBody(BaseModel):
    shift_code: str
    machine_id: int
    rack_ids: list[int] = Field(default_factory=list)
    brick_plan: int = 0
    note: str = ""


class BrickBody(BaseModel):
    brick_count: int


@app.get("/api/machines")
def api_machines(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return press_batch_flow.list_machines(db())


@app.get("/api/shifts")
def api_shifts(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return press_batch_flow.list_shifts(db())


@app.get("/api/shifts/{shift_id}")
def api_shift(shift_id: int, authorization: str | None = Header(default=None)):
    actor_from(authorization)
    row = press_batch_flow.get_shift(db(), shift_id)
    if not row:
        raise HTTPException(status_code=404, detail="机次不存在")
    row = dict(row)
    row["links"] = press_batch_flow.shift_links(db(), shift_id)
    row["samples"] = calorific_flow.list_samples(db(), shift_id)
    return row


@app.post("/api/shifts")
def api_open_shift(body: ShiftBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return press_batch_flow.open_shift(
            db(),
            shift_code=body.shift_code,
            machine_id=body.machine_id,
            rack_ids=body.rack_ids,
            brick_plan=body.brick_plan,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.patch("/api/shifts/{shift_id}/bricks")
def api_bricks(shift_id: int, body: BrickBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return press_batch_flow.record_bricks(db(), shift_id, body.brick_count, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/shifts/{shift_id}/batch")
def api_batch(shift_id: int, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return press_batch_flow.close_batch(db(), shift_id, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


# ---------- calorific ----------
class SampleBody(BaseModel):
    shift_id: int
    mj_per_kg: float | None = None
    moisture_pct: float
    use_stub: bool = False


class CertBody(BaseModel):
    cert_code: str
    shift_id: int
    as_shadow: bool = False


@app.get("/api/certs")
def api_certs(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return calorific_flow.list_certs(db())


@app.post("/api/cal-samples")
def api_cal_sample(body: SampleBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return calorific_flow.capture_sample(
            db(),
            shift_id=body.shift_id,
            mj_per_kg=body.mj_per_kg,
            moisture_pct=body.moisture_pct,
            use_stub=body.use_stub,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/certs")
def api_cert(body: CertBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return calorific_flow.issue_cert(
            db(),
            cert_code=body.cert_code,
            shift_id=body.shift_id,
            as_shadow=body.as_shadow,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- stack ----------
class StackBody(BaseModel):
    stack_code: str
    yard_slot: str
    cap_tons: float


class IntakeBody(BaseModel):
    intake_code: str
    stack_id: int
    cert_id: int
    tons_in: float
    as_shadow: bool = False


@app.get("/api/stacks")
def api_stacks(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return stack_flow.list_stacks(db())


@app.post("/api/stacks")
def api_create_stack(body: StackBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return stack_flow.create_stack(
            db(),
            stack_code=body.stack_code,
            yard_slot=body.yard_slot,
            cap_tons=body.cap_tons,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/intakes")
def api_intakes(
    authorization: str | None = Header(default=None),
    stack_id: int | None = None,
):
    actor_from(authorization)
    return stack_flow.list_intakes(db(), stack_id)


@app.post("/api/intakes")
def api_intake(body: IntakeBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return stack_flow.intake_to_stack(
            db(),
            intake_code=body.intake_code,
            stack_id=body.stack_id,
            cert_id=body.cert_id,
            tons_in=body.tons_in,
            as_shadow=body.as_shadow,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- slot token · f13 仓格占用牌 / 倒垛协同 ----------
class SlotBody(BaseModel):
    slot_code: str
    yard_slot: str = ""
    slot_name: str = ""
    yard_zone: str = "夜班垛场"
    cap_tons: float = 0
    note: str = ""


class ClaimTokenBody(BaseModel):
    request_code: str
    slot_id: int | None = None
    slot_code: str | None = None
    slot: str | None = None
    stack_id: int | None = None
    stack_code: str | None = None
    note: str = ""


class RelocateBody(BaseModel):
    relocate_code: str
    stack_id: int | None = None
    stack_code: str | None = None
    slot_id: int | None = None
    slot_code: str | None = None
    slot: str | None = None
    token_code: str = ""
    note: str = ""


@app.get("/api/slots")
def api_slots(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return slot_flow.list_slots(db())


@app.get("/api/yard-slots")
def api_yard_slots(authorization: str | None = Header(default=None)):
    """仓格列表别名（占用页契约兼容）。"""
    actor_from(authorization)
    return slot_flow.list_slots(db())


@app.get("/api/occupancy")
def api_occupancy(authorization: str | None = Header(default=None)):
    """仓格占用看板：仓格投影 + 正式戳 + 争用痕 + 近期倒垛。"""
    actor_from(authorization)
    return slot_flow.slot_board(db())


@app.post("/api/slots")
def api_create_slot(body: SlotBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return slot_flow.create_slot(
            db(),
            slot_code=body.slot_code,
            yard_slot=body.yard_slot,
            slot_name=body.slot_name,
            yard_zone=body.yard_zone,
            cap_tons=body.cap_tons,
            note=body.note,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/slot-tokens")
def api_slot_tokens(
    authorization: str | None = Header(default=None),
    slot_id: int | None = None,
    active: bool = False,
):
    actor_from(authorization)
    return slot_flow.list_tokens(db(), slot_id=slot_id, active_only=active)


@app.post("/api/slot-tokens")
def api_claim_slot_token(body: ClaimTokenBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return slot_flow.claim_slot_token(
            db(),
            request_code=body.request_code,
            actor=user["login_name"],
            slot_id=body.slot_id,
            slot_code=body.slot_code,
            slot=body.slot,
            stack_id=body.stack_id,
            stack_code=body.stack_code or "",
            note=body.note,
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/slots/{slot_ref}/claim")
def api_claim_slot_by_ref(
    slot_ref: str,
    body: ClaimTokenBody,
    authorization: str | None = Header(default=None),
):
    user = actor_from(authorization, write=True)
    try:
        return slot_flow.claim_slot_token(
            db(),
            request_code=body.request_code,
            actor=user["login_name"],
            slot_id=body.slot_id,
            slot_code=body.slot_code or slot_ref,
            slot=body.slot or slot_ref,
            stack_id=body.stack_id,
            stack_code=body.stack_code or "",
            note=body.note,
        )
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/slots/{slot_ref}/occupy")
def api_occupy_slot_by_ref(
    slot_ref: str,
    body: ClaimTokenBody,
    authorization: str | None = Header(default=None),
):
    """抢占别名：/api/slots/{ref}/occupy 等价于 /claim。"""
    return api_claim_slot_by_ref(slot_ref, body, authorization)


@app.post("/api/occupancy/claim")
def api_occupancy_claim(body: ClaimTokenBody, authorization: str | None = Header(default=None)):
    """占用裁决别名：/api/occupancy/claim。"""
    return api_claim_slot_token(body, authorization)


@app.get("/api/slot-board")
def api_slot_board(authorization: str | None = Header(default=None)):
    """仓格占用看板别名。"""
    actor_from(authorization)
    return slot_flow.slot_board(db())


@app.post("/api/slot-tokens/{token_code}/release")
def api_release_slot_token(token_code: str, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return slot_flow.release_token(db(), token_code, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


@app.post("/api/slots/{slot_ref}/release")
def api_release_slot(slot_ref: str, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return slot_flow.release_slot(db(), slot_ref, user["login_name"])
    except Exception as e:
        raise map_err(e) from e


@app.get("/api/relocations")
def api_relocations(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return relocate_flow.list_relocations(db())


@app.get("/api/stack-relocations")
def api_stack_relocations(authorization: str | None = Header(default=None)):
    """倒垛记录别名。"""
    actor_from(authorization)
    return relocate_flow.list_relocations(db())


@app.post("/api/slot-token")
def api_claim_slot_token_singular(
    body: ClaimTokenBody, authorization: str | None = Header(default=None)
):
    """占用牌发放单数路径别名：/api/slot-token。"""
    return api_claim_slot_token(body, authorization)


@app.get("/api/slot-token")
def api_slot_tokens_singular(authorization: str | None = Header(default=None)):
    """占用牌台账单数路径别名：/api/slot-token。"""
    return api_slot_tokens(authorization)


@app.post("/api/relocate")
def api_relocate_alias(body: RelocateBody, authorization: str | None = Header(default=None)):
    """倒垛提交别名：/api/relocate。"""
    return api_relocate(body, authorization)


@app.post("/api/stack-relocations")
def api_stack_relocate_alias(body: RelocateBody, authorization: str | None = Header(default=None)):
    """倒垛提交别名：/api/stack-relocations。"""
    return api_relocate(body, authorization)


@app.post("/api/relocations")
def api_relocate(body: RelocateBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return relocate_flow.create_relocation(
            db(),
            relocate_code=body.relocate_code,
            actor=user["login_name"],
            stack_id=body.stack_id,
            stack_code=body.stack_code or "",
            slot_id=body.slot_id,
            slot_code=body.slot_code,
            slot=body.slot,
            token_code=body.token_code or "",
            note=body.note,
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- ship ----------
class DispatchBody(BaseModel):
    dispatch_code: str
    stack_id: int
    cert_id: int
    tons_out: float
    berth: str = ""


@app.get("/api/dispatches")
def api_dispatches(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return ship_flow.list_dispatches(db())


@app.post("/api/dispatches")
def api_dispatch(body: DispatchBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    try:
        return ship_flow.dispatch_tons(
            db(),
            dispatch_code=body.dispatch_code,
            stack_id=body.stack_id,
            cert_id=body.cert_id,
            tons_out=body.tons_out,
            berth=body.berth,
            actor=user["login_name"],
        )
    except Exception as e:
        raise map_err(e) from e


# ---------- stubs ----------
class StubCalBody(BaseModel):
    linked: bool
    last_mj_kg: float | None = None


class StubMoistBody(BaseModel):
    linked: bool
    last_pct: float | None = None


@app.get("/api/stubs/calorimeter")
def api_stub_cal(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return calorimeter_stub.get_state(db())


@app.patch("/api/stubs/calorimeter")
def api_patch_cal(body: StubCalBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    return calorimeter_stub.set_state(
        db(), linked=body.linked, last_mj_kg=body.last_mj_kg, actor=user["login_name"]
    )


@app.get("/api/stubs/moisture")
def api_stub_moist(authorization: str | None = Header(default=None)):
    actor_from(authorization)
    return moisture_stub.get_state(db())


@app.patch("/api/stubs/moisture")
def api_patch_moist(body: StubMoistBody, authorization: str | None = Header(default=None)):
    user = actor_from(authorization, write=True)
    return moisture_stub.set_state(
        db(), linked=body.linked, last_pct=body.last_pct, actor=user["login_name"]
    )


@app.get("/health")
def health():
    return {"ok": True, "product": "peatbriq"}


@app.get("/")
def root_page():
    return FileResponse(FRONTEND / "index.html")


app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/{page_name}.html")
def html_page(page_name: str):
    path = FRONTEND / f"{page_name}.html"
    if path.is_file():
        return FileResponse(path)
    raise HTTPException(status_code=404, detail="页面不存在")