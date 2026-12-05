/** 泥炭压砖燃料台 · 页内逻辑 */
(function () {
  const PAGE = document.body.dataset.page || "home";
  const main = document.getElementById("main");
  const flashEl = document.getElementById("flash");

  function flash(msg, kind) {
    if (!flashEl) return;
    flashEl.className = "flash " + (kind || "");
    flashEl.textContent = msg;
    flashEl.hidden = !msg;
  }

  function el(tag, cls, html) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (html != null) n.innerHTML = html;
    return n;
  }

  function tableFrom(rows, cols) {
    if (!rows || !rows.length) return "<p class='muted'>暂无记录</p>";
    let h = "<table class='data'><thead><tr>";
    cols.forEach((c) => {
      h += `<th>${c.label}</th>`;
    });
    h += "</tr></thead><tbody>";
    rows.forEach((row) => {
      h += "<tr>";
      cols.forEach((c) => {
        const v = c.fmt ? c.fmt(row) : row[c.key];
        h += `<td>${v ?? ""}</td>`;
      });
      h += "</tr>";
    });
    h += "</tbody></table>";
    return h;
  }

  async function renderHome() {
    const [dash, meta] = await Promise.all([API.get("/api/dashboard"), API.get("/api/meta")]);
    const chain = (meta.trace_chain || [])
      .map((s) => `<span>${s}</span>`)
      .join("");
    main.innerHTML = `
      <div class="card"><h2>主链路追溯</h2><div class="chain">${chain}</div>
      <p class="muted">${meta.blurb || ""}</p></div>
      <div class="grid">
        <div class="card"><h2>湿基采掘</h2><div class="stat">${dash.cut.wet_tons_total}</div>
          <span class="muted">累计湿吨 · 已清塘 ${dash.cut.cleared_count}/${dash.cut.pit_count}</span></div>
        <div class="card"><h2>晾晒架次</h2><div class="stat">${dash.dry.open_racks}</div>
          <span class="muted">进行中 / 共 ${dash.dry.rack_total} 架</span></div>
        <div class="card"><h2>压砖机次</h2><div class="stat">${dash.press.batched_count}</div>
          <span class="muted">已结批</span></div>
        <div class="card"><h2>垛场余吨</h2><div class="stat">${dash.stack.remain_tons_total}</div>
          <span class="muted">垛位 ${dash.stack.stack_count}</span></div>
        <div class="card"><h2>仓格占用牌</h2><div class="stat">${dash.slot ? dash.slot.occupied_count : 0}/${dash.slot ? dash.slot.slot_count : 0}</div>
          <span class="muted">正式戳 ${dash.slot ? dash.slot.formal_token_count : 0} 枚 ·
            <a href="/slot.html">占用页</a> · <a href="/relocate.html">倒垛页</a></span></div>
        <div class="card"><h2>累计发运</h2><div class="stat">${dash.ship.shipped_tons}</div>
          <span class="muted">扣垛吨</span></div>
        <div class="card"><h2>外置仪器</h2>
          <p>热量计：<span class="badge ${dash.calorimeter.linked ? "ok" : "warn"}">${dash.calorimeter.linked ? "已联" : "空桩"}</span></p>
          <p>含水仪：<span class="badge ${dash.moisture_meter.linked ? "ok" : "warn"}">${dash.moisture_meter.linked ? "已联" : "空桩"}</span></p>
        </div>
      </div>
      <div class="card handbook"><h2>作业手册</h2><ul>
        ${(meta.handbook || []).map((b) => `<li><strong>${b.title}</strong> — ${b.body}</li>`).join("")}
      </ul></div>`;
  }

  async function renderCut() {
    const pits = await API.get("/api/pits");
    const ledgers = await API.get("/api/ledgers");
    const zones = await API.get("/api/ref/zones");
    const zoneOpts = zones.map((z) => `<option value="${z.zone}">${z.zone}</option>`).join("");
    main.innerHTML = `
      <div class="grid">
        <div class="card">
          <h2>新建采掘塘</h2>
          <form class="inline" id="form-pit">
            <label>塘号<input name="pit_code" required /></label>
            <label>采区<select name="zone_name">${zoneOpts}</select></label>
            <label>预报湿吨<input name="wet_reserve_t" type="number" step="0.1" required /></label>
            <label>备注<input name="note" /></label>
            <button type="submit">登记塘</button>
          </form>
        </div>
        <div class="card">
          <h2>湿基采掘单</h2>
          <form class="inline" id="form-ledger">
            <label>单号<input name="ledger_code" required /></label>
            <label>塘<select name="pit_id">${pits.map((p) => `<option value="${p.id}">${p.pit_code}</option>`).join("")}</select></label>
            <label>湿吨<input name="wet_tons" type="number" step="0.1" required /></label>
            <label>品级<input name="fibre_grade" value="混合" /></label>
            <button type="submit">登记湿吨</button>
          </form>
        </div>
      </div>
      <div class="card">
        <h2>采掘塘一览</h2>
        ${tableFrom(pits, [
          { key: "pit_code", label: "塘号" },
          { key: "zone_name", label: "采区" },
          { key: "wet_reserve_t", label: "余量预报" },
          {
            key: "cleared",
            label: "核清",
            fmt: (r) =>
              r.cleared
                ? "<span class='badge ok'>已清</span>"
                : "<span class='badge warn'>未清</span>",
          },
          { key: "operator", label: "工长" },
        ])}
        <p class="muted">未核清塘禁止挂晾晒架次。</p>
        <div id="pit-actions"></div>
      </div>
      <div class="card">
        <h2>采掘单</h2>
        ${tableFrom(ledgers, [
          { key: "ledger_code", label: "单号" },
          { key: "pit_code", label: "塘" },
          { key: "wet_tons", label: "湿吨" },
          { key: "fibre_grade", label: "纤维品级" },
          { key: "status", label: "状态" },
        ])}
      </div>`;
    const act = document.getElementById("pit-actions");
    pits
      .filter((p) => !p.cleared)
      .forEach((p) => {
        const b = el("button", "secondary", `核清 ${p.pit_code}`);
        b.type = "button";
        b.onclick = async () => {
          try {
            await API.post(`/api/pits/${p.id}/clear`, {});
            flash("已核清湿吨", "ok");
            renderCut();
          } catch (e) {
            flash(e.message, "err");
          }
        };
        act.appendChild(b);
      });
    document.getElementById("form-pit").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/pits", Object.fromEntries(fd));
        flash("采掘塘已登记", "ok");
        renderCut();
      } catch (e) {
        flash(e.message, "err");
      }
    };
    document.getElementById("form-ledger").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const body = Object.fromEntries(fd);
      body.pit_id = parseInt(body.pit_id, 10);
      body.wet_tons = parseFloat(body.wet_tons);
      try {
        await API.post("/api/ledgers", body);
        flash("采掘单已入账", "ok");
        renderCut();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderDry() {
    const racks = await API.get("/api/racks");
    const ledgers = await API.get("/api/ledgers");
    const elig = ledgers.filter((l) => l.cleared && l.status !== "晾晒中");
    main.innerHTML = `
      <div class="card">
        <h2>开晾晒架次</h2>
        <form class="inline" id="form-rack">
          <label>架号<input name="rack_code" required /></label>
          <label>模式<select name="drying_mode">
            <option>露天条架</option><option>棚内翻晒</option><option>热风辅助</option>
          </select></label>
          <label>挂接采掘单<select name="ledger_id">${elig.map((l) => `<option value="${l.id}">${l.ledger_code}</option>`).join("")}</select></label>
          <label>备注<input name="note" /></label>
          <button type="submit">开架</button>
        </form>
      </div>
      <div class="card">
        <h2>含水采集</h2>
        <form class="inline" id="form-moist">
          <label>架次<select name="rack_id">${racks.filter((r) => !r.closed).map((r) => `<option value="${r.id}">${r.rack_code}</option>`).join("")}</select></label>
          <label>手工含水%<input name="moisture_pct" type="number" step="0.1" /></label>
          <label><input name="use_stub" type="checkbox" /> 用快测仪空桩</label>
          <button type="submit">记含水</button>
        </form>
      </div>
      <div class="card">
        <h2>晾晒架一览</h2>
        ${tableFrom(racks, [
          { key: "rack_code", label: "架号" },
          { key: "drying_mode", label: "模式" },
          { key: "target_moisture", label: "目标%" },
          {
            key: "closed",
            label: "收杆",
            fmt: (r) => (r.closed ? `已收 ${r.avg_moisture?.toFixed?.(1) ?? r.avg_moisture}%` : "进行中"),
          },
        ])}
        <div id="rack-close"></div>
      </div>`;
    const rc = document.getElementById("rack-close");
    racks
      .filter((r) => !r.closed)
      .forEach((r) => {
        const b = el("button", "", `收杆 ${r.rack_code}`);
        b.onclick = async () => {
          try {
            await API.post(`/api/racks/${r.id}/close`, {});
            flash("架次已收杆", "ok");
            renderDry();
          } catch (e) {
            flash(e.message, "err");
          }
        };
        rc.appendChild(b);
      });
    document.getElementById("form-rack").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const lid = parseInt(fd.get("ledger_id"), 10);
      try {
        await API.post("/api/racks", {
          rack_code: fd.get("rack_code"),
          drying_mode: fd.get("drying_mode"),
          ledger_ids: [lid],
          note: fd.get("note") || "",
        });
        flash("晾晒架已开启", "ok");
        renderDry();
      } catch (e) {
        flash(e.message, "err");
      }
    };
    document.getElementById("form-moist").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/dry-readings", {
          rack_id: parseInt(fd.get("rack_id"), 10),
          moisture_pct: fd.get("moisture_pct") ? parseFloat(fd.get("moisture_pct")) : null,
          use_stub: fd.get("use_stub") === "on",
        });
        flash("含水已采集", "ok");
        renderDry();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderPress() {
    const machines = await API.get("/api/machines");
    const racks = (await API.get("/api/racks")).filter((r) => r.closed);
    const shifts = await API.get("/api/shifts");
    main.innerHTML = `
      <div class="card">
        <h2>开压砖机次</h2>
        <form class="inline" id="form-shift">
          <label>机次号<input name="shift_code" required /></label>
          <label>机台<select name="machine_id">${machines.map((m) => `<option value="${m.id}">${m.machine_code}</option>`).join("")}</select></label>
          <label>晾晒架<select name="rack_id">${racks.map((r) => `<option value="${r.id}">${r.rack_code}</option>`).join("")}</select></label>
          <label>计划砖数<input name="brick_plan" type="number" value="300" /></label>
          <button type="submit">开机次</button>
        </form>
      </div>
      <div class="card">
        <h2>结批</h2>
        <p class="muted">须先录入实际砖数，再点结批。未结批禁止正式热值证。</p>
        <div id="shift-ops"></div>
      </div>
      <div class="card">
        <h2>机次列表</h2>
        ${tableFrom(shifts, [
          { key: "shift_code", label: "机次" },
          { key: "machine_code", label: "机台" },
          { key: "brick_count", label: "砖数" },
          { key: "feed_tons", label: "投料干吨" },
          {
            key: "batched",
            label: "结批",
            fmt: (r) => (r.batched ? `<span class="badge ok">${r.batch_token}</span>` : "进行中"),
          },
        ])}
      </div>`;
    const ops = document.getElementById("shift-ops");
    shifts
      .filter((s) => !s.batched)
      .forEach((s) => {
        const wrap = el("div", "inline");
        const inp = el("input");
        inp.type = "number";
        inp.value = s.brick_count || s.brick_plan || 100;
        const b1 = el("button", "", "记砖数");
        b1.onclick = async () => {
          try {
            await API.patch(`/api/shifts/${s.id}/bricks`, { brick_count: parseInt(inp.value, 10) });
            flash("砖数已更新", "ok");
            renderPress();
          } catch (e) {
            flash(e.message, "err");
          }
        };
        const b2 = el("button", "secondary", "结批");
        b2.onclick = async () => {
          try {
            await API.post(`/api/shifts/${s.id}/batch`, {});
            flash("机次已结批", "ok");
            renderPress();
          } catch (e) {
            flash(e.message, "err");
          }
        };
        wrap.append(`机次 ${s.shift_code} `, inp, b1, b2);
        ops.appendChild(wrap);
      });
    document.getElementById("form-shift").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/shifts", {
          shift_code: fd.get("shift_code"),
          machine_id: parseInt(fd.get("machine_id"), 10),
          rack_ids: [parseInt(fd.get("rack_id"), 10)],
          brick_plan: parseInt(fd.get("brick_plan"), 10) || 0,
          note: "",
        });
        flash("机次已开启", "ok");
        renderPress();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderCalorific() {
    const shifts = await API.get("/api/shifts");
    const certs = await API.get("/api/certs");
    const open = shifts.filter((s) => s.batched || true);
    main.innerHTML = `
      <div class="card">
        <h2>热值采样</h2>
        <form class="inline" id="form-sample">
          <label>机次<select name="shift_id">${open.map((s) => `<option value="${s.id}">${s.shift_code}</option>`).join("")}</select></label>
          <label>绑水%<input name="moisture_pct" type="number" step="0.1" value="22" required /></label>
          <label>手工 MJ/kg<input name="mj_per_kg" type="number" step="0.01" /></label>
          <label><input name="use_stub" type="checkbox" checked /> 热量计空桩</label>
          <button type="submit">记样</button>
        </form>
      </div>
      <div class="card">
        <h2>出热值证</h2>
        <form class="inline" id="form-cert">
          <label>证号<input name="cert_code" required /></label>
          <label>机次<select name="shift_id">${shifts.map((s) => `<option value="${s.id}">${s.shift_code}</option>`).join("")}</select></label>
          <label><input name="as_shadow" type="checkbox" /> 影子证</label>
          <button type="submit">出证</button>
        </form>
        <p class="muted">正式证须机次已结批。影子证不能垛入库或发运。</p>
      </div>
      <div class="card">
        <h2>热值证列表</h2>
        ${tableFrom(certs, [
          { key: "cert_code", label: "证号" },
          { key: "shift_code", label: "机次" },
          { key: "grade", label: "档位" },
          { key: "mj_per_kg", label: "MJ/kg" },
          { key: "status", label: "状态" },
        ])}
      </div>`;
    document.getElementById("form-sample").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/cal-samples", {
          shift_id: parseInt(fd.get("shift_id"), 10),
          moisture_pct: parseFloat(fd.get("moisture_pct")),
          mj_per_kg: fd.get("mj_per_kg") ? parseFloat(fd.get("mj_per_kg")) : null,
          use_stub: fd.get("use_stub") === "on",
        });
        flash("热值样已记", "ok");
        renderCalorific();
      } catch (e) {
        flash(e.message, "err");
      }
    };
    document.getElementById("form-cert").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/certs", {
          cert_code: fd.get("cert_code"),
          shift_id: parseInt(fd.get("shift_id"), 10),
          as_shadow: fd.get("as_shadow") === "on",
        });
        flash("热值证已出", "ok");
        renderCalorific();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderStack() {
    const stacks = await API.get("/api/stacks");
    const certs = (await API.get("/api/certs")).filter((c) => !c.is_shadow && c.status === "正式");
    const intakes = await API.get("/api/intakes");
    const slots = await API.get("/api/slots");
    main.innerHTML = `
      <div class="card">
        <h2>垛场页 · 垛码入库</h2>
        <form class="inline" id="form-intake">
          <label>入库单<input name="intake_code" required /></label>
          <label>垛<select name="stack_id">${stacks.map((s) => `<option value="${s.id}">${s.stack_code}</option>`).join("")}</select></label>
          <label>热值证<select name="cert_id">${certs.map((c) => `<option value="${c.id}">${c.cert_code}</option>`).join("")}</select></label>
          <label>吨<input name="tons_in" type="number" step="0.1" required /></label>
          <button type="submit">入库</button>
        </form>
        <p class="muted">倒垛挪格请走 <a href="/relocate.html">倒垛页</a>，并先在 <a href="/slot.html">占用页</a> 取得目标仓格的「仓格占用牌」。</p>
      </div>
      <div class="card">
        <h2>垛位账</h2>
        ${tableFrom(stacks, [
          { key: "stack_code", label: "垛码" },
          { key: "yard_slot", label: "当前场位" },
          { key: "remain_tons", label: "余吨" },
          { key: "cap_tons", label: "容量" },
          { key: "status", label: "状态" },
        ])}
      </div>
      <div class="card">
        <h2>垛场仓格 · 占用牌投影</h2>
        ${tableFrom(slots, [
          { key: "slot_code", label: "仓格编号" },
          { key: "yard_slot", label: "场位" },
          { key: "yard_zone", label: "场区" },
          {
            key: "occupied",
            label: "占用裁决",
            fmt: (r) =>
              r.occupied
                ? `<span class="badge ok">已占 · ${r.active_actor}</span>`
                : "<span class='badge'>空闲</span>",
          },
          { key: "active_token_code", label: "正式占用牌" },
          { key: "active_request_code", label: "胜方请求" },
        ])}
        <p class="muted">已占状态只来自正式戳；竞用败方仅留争用痕，不会把仓格刷成已占。</p>
      </div>
      <div class="card">
        <h2>入库记录</h2>
        ${tableFrom(intakes, [
          { key: "intake_code", label: "单号" },
          { key: "stack_code", label: "垛" },
          { key: "cert_code", label: "热值证" },
          { key: "tons_in", label: "吨" },
          { key: "status", label: "状态" },
        ])}
      </div>`;
    document.getElementById("form-intake").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/intakes", {
          intake_code: fd.get("intake_code"),
          stack_id: parseInt(fd.get("stack_id"), 10),
          cert_id: parseInt(fd.get("cert_id"), 10),
          tons_in: parseFloat(fd.get("tons_in")),
          as_shadow: false,
        });
        flash("已垛入库", "ok");
        renderStack();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderShip() {
    const stacks = (await API.get("/api/stacks")).filter((s) => s.remain_tons > 0);
    const certs = (await API.get("/api/certs")).filter(
      (c) => !c.is_shadow && c.status === "正式" && (c.grade === "优燃" || c.grade === "合格")
    );
    const rows = await API.get("/api/dispatches");
    const berths = await API.get("/api/ref/berths");
    main.innerHTML = `
      <div class="card">
        <h2>发运扣垛</h2>
        <form class="inline" id="form-ship">
          <label>发运单<input name="dispatch_code" required /></label>
          <label>垛<select name="stack_id">${stacks.map((s) => `<option value="${s.id}">${s.stack_code} (${s.remain_tons}t)</option>`).join("")}</select></label>
          <label>热值证<select name="cert_id">${certs.map((c) => `<option value="${c.id}">${c.cert_code}</option>`).join("")}</select></label>
          <label>吨<input name="tons_out" type="number" step="0.1" required /></label>
          <label>泊位<select name="berth">${berths.map((b) => `<option>${b.berth}</option>`).join("")}</select></label>
          <button type="submit">扣垛发运</button>
        </form>
        <p class="muted">无合格正式热值证禁止扣吨。</p>
      </div>
      <div class="card">
        <h2>发运记录</h2>
        ${tableFrom(rows, [
          { key: "dispatch_code", label: "单号" },
          { key: "stack_code", label: "垛" },
          { key: "tons_out", label: "吨" },
          { key: "berth", label: "泊位" },
          { key: "grade", label: "证档" },
        ])}
      </div>`;
    document.getElementById("form-ship").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/dispatches", {
          dispatch_code: fd.get("dispatch_code"),
          stack_id: parseInt(fd.get("stack_id"), 10),
          cert_id: parseInt(fd.get("cert_id"), 10),
          tons_out: parseFloat(fd.get("tons_out")),
          berth: fd.get("berth"),
        });
        flash("发运已记账", "ok");
        renderShip();
      } catch (e) {
        flash(e.message, "err");
      }
    };
  }

  async function renderStubs() {
    const cal = await API.get("/api/stubs/calorimeter");
    const moist = await API.get("/api/stubs/moisture");
    const mutex = await API.get("/api/mutex");
    main.innerHTML = `
      <div class="grid">
        <div class="card">
          <h2>氧弹热量计空桩</h2>
          <p>联机：${cal.linked ? "是" : "否"} · 最近 ${cal.last_mj_kg ?? "—"} MJ/kg</p>
          <form class="inline" id="form-cal">
            <label><input name="linked" type="checkbox" ${cal.linked ? "checked" : ""}/> 联机</label>
            <label>MJ/kg<input name="last_mj_kg" type="number" step="0.01" value="${cal.last_mj_kg ?? 19}" /></label>
            <button type="submit">保存</button>
          </form>
        </div>
        <div class="card">
          <h2>含水快测仪空桩</h2>
          <p>联机：${moist.linked ? "是" : "否"} · 最近 ${moist.last_pct ?? "—"} %</p>
          <form class="inline" id="form-mst">
            <label><input name="linked" type="checkbox" ${moist.linked ? "checked" : ""}/> 联机</label>
            <label>含水%<input name="last_pct" type="number" step="0.1" value="${moist.last_pct ?? 25}" /></label>
            <button type="submit">保存</button>
          </form>
        </div>
      </div>
      <div class="card">
        <h2>互斥痕迹</h2>
        ${tableFrom(mutex.traces || [], [
          { key: "lock_name", label: "锁" },
          { key: "actor", label: "工号" },
          { key: "outcome", label: "结果" },
          { key: "created_at", label: "时间" },
        ])}
      </div>`;
    document.getElementById("form-cal").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      await API.patch("/api/stubs/calorimeter", {
        linked: fd.get("linked") === "on",
        last_mj_kg: parseFloat(fd.get("last_mj_kg")),
      });
      flash("热量计桩已更新", "ok");
      renderStubs();
    };
    document.getElementById("form-mst").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      await API.patch("/api/stubs/moisture", {
        linked: fd.get("linked") === "on",
        last_pct: parseFloat(fd.get("last_pct")),
      });
      flash("含水仪桩已更新", "ok");
      renderStubs();
    };
  }

  // ---------- f13 仓格占用页 ----------
  function stampBadge(s) {
    return s
      ? `<span class="badge ok">已占 · ${s.active_actor || ""}</span>`
      : "<span class='badge'>空闲</span>";
  }

  function traceBadge(outcome) {
    if (outcome === "won") return "<span class='badge ok'>胜 · 发牌</span>";
    if (outcome === "lost") return "<span class='badge warn'>败 · 争用痕</span>";
    return `<span class='badge'>${outcome ?? ""}</span>`;
  }

  async function renderSlot() {
    const [slots, tokens, mutexState, stacks] = await Promise.all([
      API.get("/api/slots"),
      API.get("/api/slot-tokens"),
      API.get("/api/mutex"),
      API.get("/api/stacks"),
    ]);
    const contests = (mutexState.traces || []).filter((t) =>
      (t.lock_name || "").startsWith("仓格占用牌")
    );
    const ts = Date.now().toString(36);
    const slotOpts = slots
      .map(
        (s) =>
          `<option value="${s.id}">${s.slot_code} · ${s.yard_slot || s.slot_name || ""}${
            s.occupied ? "（已占:" + (s.active_actor || "") + "）" : "（空闲）"
          }</option>`
      )
      .join("");
    const stackOpts =
      `<option value="">不绑垛</option>` +
      stacks.map((s) => `<option value="${s.id}">${s.stack_code}（${s.yard_slot}）</option>`).join("");

    main.innerHTML = `
      <div class="card">
        <h2>仓格占用牌 · 夜班裁决</h2>
        <p class="muted">
          锁名 <strong>「仓格占用牌」</strong>。两个倒垛请求同抢一个仓格时，占用写入与占有锁共提交，
          只裁一枚正式戳：<strong>胜方发牌落账，败方整笔回滚、只留争用痕</strong>。
          占用状态只认正式戳，争用痕不会把败方刷成已占；禁止双枚正式戳。
        </p>
        <div class="slot-grid" id="slot-grid">
          ${slots
            .map(
              (s) => `
            <div class="slot-cell ${s.occupied ? "occupied" : "free"}">
              <div class="slot-code">${s.slot_code}</div>
              <div class="slot-place">${s.yard_slot || s.slot_name || ""} · ${s.yard_zone || ""}</div>
              <div class="slot-cap">容量 ${s.cap_tons ?? 0}t</div>
              <div class="slot-state">${stampBadge(s)}</div>
              ${
                s.occupied
                  ? `<div class="slot-token">牌号 ${s.active_token_code}<br/>请求 ${s.active_request_code}</div>`
                  : `<div class="slot-token muted">无正式占用戳</div>`
              }
            </div>`
            )
            .join("")}
        </div>
      </div>

      <div class="grid">
        <div class="card">
          <h2>发放占用牌（单请求）</h2>
          <form class="inline" id="form-claim">
            <label>仓格<select name="slot_id">${slotOpts}</select></label>
            <label>占用请求号<input name="request_code" value="RD-NIGHT-${ts}" required /></label>
            <label>关联垛<select name="stack_id">${stackOpts}</select></label>
            <button type="submit">抢牌裁决</button>
          </form>
        </div>
        <div class="card">
          <h2>新建仓格</h2>
          <form class="inline" id="form-slot">
            <label>仓格编号<input name="slot_code" placeholder="CG-F13-01" required /></label>
            <label>场位名<input name="yard_slot" placeholder="夜班甲格" /></label>
            <label>容量吨<input name="cap_tons" type="number" step="0.1" value="500" /></label>
            <button type="submit" class="secondary">登记仓格</button>
          </form>
        </div>
      </div>

      <div class="card">
        <h2>夹具 · 双请求同格双占（并发演练）</h2>
        <p class="muted">同一仓格同时发出两个不同请求号；后端原子裁决，结果应恰为一胜一败、正式戳仅一枚。</p>
        <form class="inline" id="form-race">
          <label>目标仓格<select name="slot_id">${slotOpts}</select></label>
          <label>请求甲<input name="req_a" value="RD-RACE-A-${ts}" required /></label>
          <label>请求乙<input name="req_b" value="RD-RACE-B-${ts}" required /></label>
          <button type="submit">同时抢牌</button>
        </form>
        <div id="race-result" class="race-result"></div>
      </div>

      <div class="card">
        <h2>正式占用牌台账（正式戳）</h2>
        ${tableFrom(tokens, [
          { key: "token_code", label: "牌号" },
          { key: "slot_code", label: "仓格" },
          { key: "request_code", label: "占用请求" },
          { key: "actor", label: "工号" },
          { key: "stack_code", label: "关联垛" },
          {
            key: "status",
            label: "戳态",
            fmt: (r) =>
              r.status === "正式"
                ? "<span class='badge ok'>正式</span>"
                : "<span class='badge warn'>已释放</span>",
          },
          { key: "stamped_at", label: "打戳时间" },
          {
            key: "ops",
            label: "操作",
            fmt: (r) =>
              r.status === "正式"
                ? `<button type="button" class="secondary" data-release="${r.token_code}">归还牌</button>`
                : "",
          },
        ])}
      </div>

      <div class="card">
        <h2>仓格占用牌 · 争用痕</h2>
        ${tableFrom(contests, [
          { key: "lock_name", label: "锁名" },
          { key: "actor", label: "请求工号" },
          { key: "outcome", label: "裁决", fmt: (r) => traceBadge(r.outcome) },
          { key: "created_at", label: "时间" },
        ])}
        <p class="muted">败方只记 <code>lost</code> 争用痕；其正式占用随事务整笔回滚，不在台账中增行。</p>
      </div>`;

    document.getElementById("form-claim").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const stackVal = fd.get("stack_id");
      try {
        const tok = await API.post("/api/slot-tokens", {
          request_code: fd.get("request_code"),
          slot_id: parseInt(fd.get("slot_id"), 10),
          stack_id: stackVal ? parseInt(stackVal, 10) : null,
        });
        flash(`占用牌已发放：${tok.token_code}（${tok.lock_name}）`, "ok");
        renderSlot();
      } catch (e) {
        flash(`抢牌落败：${e.message}`, "err");
      }
    };

    document.getElementById("form-slot").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        await API.post("/api/slots", {
          slot_code: fd.get("slot_code"),
          yard_slot: fd.get("yard_slot") || fd.get("slot_code"),
          cap_tons: parseFloat(fd.get("cap_tons") || "0"),
        });
        flash("仓格已登记", "ok");
        renderSlot();
      } catch (e) {
        flash(e.message, "err");
      }
    };

    document.getElementById("form-race").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const slotId = parseInt(fd.get("slot_id"), 10);
      const reqA = fd.get("req_a");
      const reqB = fd.get("req_b");
      const box = document.getElementById("race-result");
      box.innerHTML = "<p class='muted'>双请求已并发发出，等待裁决…</p>";
      const [ra, rb] = await Promise.allSettled([
        API.post("/api/slot-tokens", { request_code: reqA, slot_id: slotId }),
        API.post("/api/slot-tokens", { request_code: reqB, slot_id: slotId }),
      ]);
      const card = (label, req, res) => {
        if (res.status === "fulfilled") {
          const t = res.value;
          return `<div class="race-item win"><strong>${label} ${req}</strong>
            <span class="badge ok">胜 · 正式戳 ${t.token_code}</span>
            <div class="muted">锁 ${t.lock_name} · 工号 ${t.actor}</div></div>`;
        }
        return `<div class="race-item lose"><strong>${label} ${req}</strong>
          <span class="badge warn">败 · 整笔回滚</span>
          <div class="muted">${String(res.reason?.message || res.reason || "")}</div></div>`;
      };
      box.innerHTML = `<div class="race-row">${card("请求甲", reqA, ra)}${card("请求乙", reqB, rb)}</div>`;
      const wins = [ra, rb].filter((r) => r.status === "fulfilled").length;
      flash(wins === 1 ? "裁决完成：恰一胜一败，正式戳仅一枚" : `裁决异常：成功 ${wins} 枚（应为 1）`, wins === 1 ? "ok" : "err");
      // 保留结果卡供阅读，稍后再整页刷新台账与仓格投影。
      setTimeout(renderSlot, 3200);
    };

    main.querySelectorAll("[data-release]").forEach((b) => {
      b.onclick = async () => {
        try {
          await API.post(`/api/slot-tokens/${encodeURIComponent(b.dataset.release)}/release`, {});
          flash("占用牌已归还，仓格回到空闲", "ok");
          renderSlot();
        } catch (e) {
          flash(e.message, "err");
        }
      };
    });
  }

  // ---------- f13 倒垛页 ----------
  async function renderRelocate() {
    const [slots, stacks, tokens, relocs] = await Promise.all([
      API.get("/api/slots"),
      API.get("/api/stacks"),
      API.get("/api/slot-tokens", { active: true }),
      API.get("/api/relocations"),
    ]);
    const slotOpts = slots
      .map((s) => `<option value="${s.id}">${s.slot_code} · ${s.yard_slot || ""}${s.occupied ? "（已占）" : "（空闲）"}</option>`)
      .join("");
    const stackOpts = stacks
      .map((s) => `<option value="${s.id}">${s.stack_code} · ${s.yard_slot} · 余 ${s.remain_tons}t</option>`)
      .join("");
    const tokenOpts =
      `<option value="">自动取用目标仓格的有效正式牌</option>` +
      tokens
        .map((t) => `<option value="${t.token_code}">${t.token_code} · ${t.slot_code} · ${t.request_code}</option>`)
        .join("");
    const ts = Date.now().toString(36);
    main.innerHTML = `
      <div class="card">
        <h2>倒垛协同 · 验牌挪垛</h2>
        <p class="muted">
          倒垛须先在<a href="/slot.html">占用页</a>抢到目标仓格的「仓格占用牌」。
          策略闸依次核验：垛真实存在（假垛拒绝）、仓格真实、牌号为已发放正式牌且与目标格一致（假牌拒绝）、
          有存量吨的垛须有合格正式热值证链。
        </p>
        <form class="inline" id="form-relocate">
          <label>倒垛单号<input name="relocate_code" value="DD-NIGHT-${ts}" required /></label>
          <label>垛<select name="stack_id">${stackOpts}</select></label>
          <label>目标仓格<select name="slot_id">${slotOpts}</select></label>
          <label>占用牌<select name="token_code">${tokenOpts}</select></label>
          <button type="submit">执行倒垛</button>
        </form>
      </div>
      <div class="card">
        <h2>倒垛记录</h2>
        ${tableFrom(relocs, [
          { key: "relocate_code", label: "倒垛单" },
          { key: "stack_code", label: "垛码" },
          { key: "from_slot_code", label: "原场位" },
          { key: "to_slot_code", label: "目标仓格" },
          { key: "token_code", label: "验明占用牌" },
          { key: "tons_moved", label: "挪垛吨" },
          { key: "actor", label: "工号" },
          { key: "status", label: "状态" },
          { key: "created_at", label: "时间" },
        ])}
      </div>
      <div class="card">
        <h2>闸口演练（幻影拦截）</h2>
        <div class="inline" id="mirage-ops"></div>
        <p class="muted">
          可一键试放：伪造牌号 <code>ZP-FAKE</code>、不存在的假垛 <code>ST-幻影</code>，
          均应被策略闸 400/404 拦截且不落任何倒垛记录。
        </p>
      </div>`;

    document.getElementById("form-relocate").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const r = await API.post("/api/relocations", {
          relocate_code: fd.get("relocate_code"),
          stack_id: parseInt(fd.get("stack_id"), 10),
          slot_id: parseInt(fd.get("slot_id"), 10),
          token_code: fd.get("token_code") || "",
        });
        flash(`倒垛完成：${r.stack_code} → ${r.to_slot_code}（凭 ${r.token_code}）`, "ok");
        renderRelocate();
      } catch (e) {
        flash(`倒垛被闸下：${e.message}`, "err");
      }
    };

    const ops = document.getElementById("mirage-ops");
    const firstSlot = slots[0];
    const addMirage = (label, body) => {
      const b = el("button", "secondary", label);
      b.type = "button";
      b.onclick = async () => {
        try {
          await API.post("/api/relocations", body);
          flash(`${label}：意外放行（应拦截）`, "err");
          renderRelocate();
        } catch (e) {
          flash(`${label}已拦截：${e.message}`, "ok");
        }
      };
      ops.appendChild(b);
    };
    if (firstSlot) {
      addMirage("假牌 ZP-FAKE 倒垛", {
        relocate_code: `DD-MIRAGE-TOKEN-${Date.now().toString(36)}`,
        stack_id: stacks[0]?.id,
        slot_id: firstSlot.id,
        token_code: "ZP-FAKE-NOT-ISSUED",
      });
      addMirage("假垛 ST-幻影 倒垛", {
        relocate_code: `DD-MIRAGE-STACK-${Date.now().toString(36)}`,
        stack_code: "ST-幻影",
        slot_id: firstSlot.id,
      });
    }
  }

  function bindNav() {
    /* 顶栏由 vue-shell.js 托管 */
  }

  const routes = {
    home: renderHome,
    cut: renderCut,
    dry: renderDry,
    press: renderPress,
    calorific: renderCalorific,
    stack: renderStack,
    slot: renderSlot,
    relocate: renderRelocate,
    ship: renderShip,
    stubs: renderStubs,
  };

  async function boot() {
    if (PAGE !== "login") API.requireAuth();
    bindNav();
    const fn = routes[PAGE];
    if (fn && main) {
      try {
        await fn();
      } catch (e) {
        flash(e.message, "err");
      }
    }
  }

  if (PAGE === "login") {
    const form = document.getElementById("login-form");
    if (form) {
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          const res = await API.login(fd.get("login_name"), fd.get("password"));
          localStorage.setItem("peatbriq_token", res.token);
          localStorage.setItem("peatbriq_user", JSON.stringify(res.user));
          window.location.href = "/index.html";
        } catch (e) {
          flash(e.message, "err");
        }
      };
    }
  } else {
    boot();
  }
})();