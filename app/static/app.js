(() => {
  "use strict";

  const state = {
    latest: null,       // last /api/response payload
    viewFrame: null,    // frame currently drawn on the topology
    viewFlood: [],      // flood links of the drawn frame
  };

  const el = (id) => document.getElementById(id);

  // ---------------------------------------------------------------- drawing
  // Fixed coordinates matching the SVG viewBox.
  const SWITCH_POS = {
    S1: { x: 130, y: 90, label: "S1" },
    S2: { x: 340, y: 90, label: "S2" },
    S3: { x: 550, y: 90, label: "S3" },
  };
  const TERM_POS = {
    T1: { x: 130, y: 26 },
    T2: { x: 340, y: 26 },
    T3: { x: 550, y: 26 },
  };
  // Each link drawn as a polyline with explicit waypoints so the standby
  // bypass can swing below the chain.
  const LINK_GEOM = {
    m12: [[184, 90], [286, 90]],
    m23: [[394, 90], [496, 90]],
    s13: [[130, 124], [130, 250], [550, 250], [550, 124]],
    t1: [[130, 62], [130, 36]],
    t2: [[340, 62], [340, 36]],
    t3: [[550, 62], [550, 36]],
  };
  const PORT_LABEL = {
    m12: { a: "S1.p1", b: "S2.p1" },
    m23: { a: "S2.p2", b: "S3.p1" },
    s13: { a: "S1.p2", b: "S3.p2" },
  };

  const SVG_NS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs = {}, text) {
    const node = document.createElementNS(SVG_NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function drawTopology(payload, frame) {
    if (!payload) return;
    const topo = payload.topology;
    const st = payload.state;
    const linksG = el("links");
    const swG = el("switches");
    const termG = el("terminals");
    const labelsG = el("labels");
    [linksG, swG, termG, labelsG].forEach((g) => (g.innerHTML = ""));

    const floodLinks = new Set(frame ? frame.flood_links : []);
    const pathLinks = new Set(frame ? frame.path : []);
    const targetLinks = new Set(frame && frame.target_routes && frame.target_routes.length
      ? frame.target_routes[0] : []);

    Object.entries(LINK_GEOM).forEach(([name, points]) => {
      const main = topo.main_links.includes(name);
      const up = main ? st.main_links[name] : true;
      const blocking = !main && st.standby_active === false ? true : false;
      const activePath = targetLinks.has(name) || pathLinks.has(name);
      const flooded = floodLinks.has(name);
      const pts = points.map((p) => p.join(",")).join(" ");
      let cls = "link";
      let stroke = "#475569";
      let width = 3;
      let dash = null;
      if (!up) {
        stroke = "#ef4444";
        width = 3;
        dash = "7 5";
        cls = "link down";
      } else if (!main && !st.standby_active) {
        stroke = "#b45309";
        dash = "6 4";
        cls = "link blocked";
      } else if (flooded && !activePath) {
        stroke = "#f59e0b";
        width = 6;
        cls = "link flood";
      }
      if (activePath) {
        stroke = "#16a34a";
        width = 7;
        cls = "link active";
      }
      // Flood halo first, so a flooded link that is also on the active
      // path still shows its flood range underneath the green route.
      if (flooded && up) {
        linksG.appendChild(svgEl("polyline", {
          points: pts, fill: "none", stroke: "#f59e0b", "stroke-width": 12,
          "stroke-linejoin": "round", "stroke-linecap": "round",
          "stroke-opacity": activePath ? 0.45 : 0.3, class: "link flood-halo",
        }));
      }
      const line = svgEl("polyline", {
        points: pts, fill: "none", stroke, "stroke-width": width,
        "stroke-linejoin": "round", "stroke-linecap": "round", class: cls,
        ...(dash ? { "stroke-dasharray": dash } : {}),
      });
      linksG.appendChild(line);

      if (!up) {
        const mid = points.length === 2
          ? [(points[0][0] + points[1][0]) / 2, points[0][1]]
          : [130, 250];
        const cross = svgEl("g", { class: "cut-mark" });
        cross.appendChild(svgEl("line", {
          x1: mid[0] - 8, y1: mid[1] - 8, x2: mid[0] + 8, y2: mid[1] + 8,
          stroke: "#fca5a5", "stroke-width": 3,
        }));
        cross.appendChild(svgEl("line", {
          x1: mid[0] + 8, y1: mid[1] - 8, x2: mid[0] - 8, y2: mid[1] + 8,
          stroke: "#fca5a5", "stroke-width": 3,
        }));
        linksG.appendChild(cross);
        const t = svgEl("text", {
          x: mid[0], y: mid[1] + 24, "text-anchor": "middle",
          fill: "#fca5a5", "font-size": 11,
        }, "断纤");
        linksG.appendChild(t);
      }

      const pl = PORT_LABEL[name];
      if (pl) {
        if (points.length === 2) {
          labelsG.appendChild(svgEl("text", {
            x: (points[0][0] + points[1][0]) / 2, y: 86,
            "text-anchor": "middle", fill: "#7c8ba1", "font-size": 8.5,
          }, `${pl.a} ↔ ${pl.b}`));
        } else {
          labelsG.appendChild(svgEl("text", {
            x: 340, y: 242, "text-anchor": "middle",
            fill: "#b45309", "font-size": 9,
          }, `${name} · ${pl.a} ↔ ${pl.b}（备用，阻塞）`));
        }
      }
    });

    // switches
    topo.switches.forEach((name) => {
      const { x, y } = SWITCH_POS[name];
      const portInfo = st.switches[name].ports;
      const g = svgEl("g", { class: "switch-node" });
      g.appendChild(svgEl("rect", {
        x: x - 54, y: y - 26, width: 108, height: 52, rx: 10,
        fill: "#1e293b", stroke: "#38bdf8", "stroke-width": 1.5,
      }));
      g.appendChild(svgEl("text", {
        x: x, y: y - 4, "text-anchor": "middle", fill: "#e2e8f0",
        "font-size": 16, "font-weight": 700,
      }, name));
      const blockingPorts = portInfo.filter((p) => p.state === "BLOCKING").map((p) => p.port);
      const downPorts = portInfo.filter((p) => p.state === "DOWN").map((p) => p.port);
      const bits = [];
      if (blockingPorts.length) bits.push(`阻塞 ${blockingPorts.join(",")}`);
      if (downPorts.length && topo.main_links.some((l) => !st.main_links[l])) {
        bits.push(`断 ${downPorts.join(",")}`);
      }
      if (bits.length) {
        g.appendChild(svgEl("text", {
          x: x, y: y + 15, "text-anchor": "middle", fill: "#94a3b8", "font-size": 9.5,
        }, bits.join(" · ")));
      }
      const macs = st.switches[name].mac_table;
      const valid = macs.filter((m) => m.valid).length;
      g.appendChild(svgEl("text", {
        x: x, y: y + 30, "text-anchor": "middle", fill: "#64748b", "font-size": 9,
      }, `MAC ${valid}/${macs.length}`));
      swG.appendChild(g);
    });

    // terminals
    Object.entries(TERM_POS).forEach(([name, { x, y }]) => {
      const host = st.hosts[name];
      const g = svgEl("g", { class: "terminal-node" });
      g.appendChild(svgEl("rect", {
        x: x - 34, y: y - 18, width: 68, height: 36, rx: 8,
        fill: "#0f172a", stroke: "#475569", "stroke-width": 1.2,
      }));
      g.appendChild(svgEl("text", {
        x: x, y: y - 2, "text-anchor": "middle", fill: "#e2e8f0",
        "font-size": 13, "font-weight": 600,
      }, name));
      g.appendChild(svgEl("text", {
        x: x, y: y + 12, "text-anchor": "middle", fill: "#64748b", "font-size": 9,
      }, host.mac));
      termG.appendChild(g);
    });
  }

  // ---------------------------------------------------------------- render
  function modeBadge(payload) {
    const st = payload.state;
    const badge = el("mode-badge");
    if (st.standby_active) {
      badge.className = "badge standby";
      badge.textContent = "备用链路接管中";
    } else {
      badge.className = "badge";
      badge.textContent = "主链路正常";
    }
  }

  function renderLinkControls(payload) {
    const st = payload.state;
    ["m12", "m23"].forEach((link) => {
      const up = st.main_links[link];
      const stateEl = el(`${link}-state`);
      stateEl.textContent = up ? "正常" : "断纤";
      stateEl.className = "link-state " + (up ? "up" : "down");
      document.querySelector(`[data-cut="${link}"]`).disabled = !up;
      document.querySelector(`[data-restore="${link}"]`).disabled = up;
      const row = document.querySelector(`.link-row[data-link="${link}"]`);
      row.classList.toggle("cut", !up);
    });
    const s13 = el("s13-state");
    s13.textContent = st.standby_active ? "转发（已接管）" : "阻塞（不转发）";
    s13.className = "link-state " + (st.standby_active ? "standby" : "up");
  }

  function renderFrame(frame) {
    const empty = el("result-empty");
    const body = el("result-body");
    const badge = el("frame-id-badge");
    if (frame && !frame.hops) {
      // Drill summary frames do not carry per-hop rows; show the same
      // metrics from the summary data instead of an empty table.
      frame = Object.assign({}, frame, {
        hops: [],
        flood_ports: [],
      });
    }
    if (!frame) {
      empty.hidden = false;
      body.hidden = true;
      badge.hidden = true;
      return;
    }
    empty.hidden = true;
    body.hidden = false;
    badge.hidden = false;
    badge.textContent = `帧 #${frame.frame_id} · ${frame.src} → ${frame.dst || "广播"}`;
    badge.className = "badge small-badge" + (frame.target_receptions > 0 || frame.dst === null ? "" : " fail");

    const target = el("metric-target");
    const hasTarget = frame.dst !== null;
    target.textContent = hasTarget ? String(frame.target_receptions) : `${frame.target_receptions} 个终端`;
    target.className = hasTarget
      ? (frame.target_receptions === 1 ? "good" : "bad")
      : (frame.target_receptions === 2 ? "good" : "bad");

    const sw = frame.hops.filter((h) => h.out_port === undefined);
    el("metric-switches").textContent = Array.from(new Set(frame.hops.map((h) => h.switch))).join(" → ") || "—";
    el("metric-flood").textContent = frame.flood_switches.length ? frame.flood_switches.join(", ") : "无泛洪";
    const staleEl = el("metric-stale");
    staleEl.textContent = frame.stale_entries.length
      ? `${frame.stale_entries.length} 条（${frame.stale_entries.filter((e) => e.port_state === "FORWARDING").length} 条端口仍通）`
      : "无";
    el("metric-loop").textContent = frame.loops_prevented
      ? `拦截 ${frame.loops_prevented} 次`
      : "未触发";

    const unreachable = el("metric-unreachable");
    if (frame.unreachable_reason) {
      unreachable.textContent = "是";
      unreachable.className = "bad";
    } else {
      unreachable.textContent = "否";
      unreachable.className = "good";
    }

    const pathChips = el("path-chips");
    pathChips.innerHTML = "";
    if (frame.dst === null) {
      pathChips.appendChild(chip("广播帧无单一路径，按右侧泛洪范围投递", "none"));
    } else if (frame.path.length === 0) {
      pathChips.appendChild(chip("无可用路径", "none"));
    } else {
      frame.path.forEach((link) => {
        const label = linkLabel(payloadTopology(), link);
        pathChips.appendChild(chip(`${link} (${label})`, "path"));
      });
    }

    const floodChips = el("flood-chips");
    floodChips.innerHTML = "";
    if (!frame.flood_switches.length) {
      floodChips.appendChild(chip("无泛洪（全部命中已知表项）", "none"));
    } else {
      frame.flood_switches.forEach((s) => floodChips.appendChild(chip(`交换机 ${s} 泛洪`, "flood")));
      (frame.flood_links || []).forEach((l) => floodChips.appendChild(chip(`链路 ${l}`, "flood")));
    }
    (frame.blocked_ports || []).forEach((p) => floodChips.appendChild(chip(`${p} 阻塞`, "blocked")));
    (frame.down_ports || []).forEach((p) => floodChips.appendChild(chip(`${p} 断纤`, "down")));

    const staleChips = el("stale-chips");
    staleChips.innerHTML = "";
    if (!frame.stale_entries.length) {
      staleChips.appendChild(chip("无过期表项", "none"));
    } else {
      frame.stale_entries.forEach((e) => {
        const stateText = e.port_state === "FORWARDING" ? "端口仍通" : `端口 ${e.port_state}`;
        staleChips.appendChild(chip(
          `${e.switch}: ${e.mac} → ${e.port}（${stateText}，epoch ${e.learned_epoch}→${e.current_epoch}）`,
          e.port_state === "FORWARDING" ? "stale-live" : "blocked"
        ));
      });
    }

    const tbody = el("hops-body");
    tbody.innerHTML = "";
    const decisions = frame.hops.filter((h) => h.decision);
    if (!decisions.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = frame.replay
        ? "自测摘要帧仅回放路径与泛洪范围；逐跳明细请在发送帧后查看。"
        : "帧未到达任何交换机。";
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    decisions.forEach((hop) => {
      const tr = document.createElement("tr");
      const cells = [
        hop.switch, hop.in_port, hop.learned, decisionLabel(hop.decision),
        hop.out_ports.length ? hop.out_ports.join(", ") : "—", noteLabel(hop),
      ];
      cells.forEach((value, i) => {
        const td = document.createElement("td");
        td.textContent = value;
        if (i === 3) td.className = `decision-${hop.decision}`;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  const DECISION_LABELS = {
    known: "查表命中",
    flood: "广播泛洪",
    "flood-unknown": "未知单播泛洪",
    "flood-stale": "旧表项失效→泛洪",
    "flood-unusable": "表项端口不可用→泛洪",
    filter: "同端口过滤",
  };
  function decisionLabel(d) {
    return DECISION_LABELS[d] || d;
  }
  function noteLabel(hop) {
    let note = hop.note || "—";
    note = note
      .replace(/stale/g, "旧表项")
      .replace(/unknown/g, "未知")
      .replace(/broadcast/g, "广播")
      .replace(/flood/gi, "泛洪")
      .replace(/refresh/gi, "刷新")
      .replace(/learn/gi, "学习")
      .replace(/move/gi, "迁移")
      .replace(/known/gi, "已知")
      .replace(/filter/gi, "过滤")
      .replace(/is not forwarding/gi, "不再转发")
      .replace(/port still/g, "端口仍为");
    return note;
  }

  const STEP_NAMES = {
    baseline: "基线：双主链路正常",
    "cut-m23": "断纤 m23（备用接管）",
    "restore-m23": "恢复 m23（切回主链路）",
    "cut-m12": "断纤 m12（备用接管）",
    "both-cut": "双主链路同时断开",
  };
  let lastPayload = null;
  function payloadTopology() {
    return lastPayload ? lastPayload.topology : { links: {} };
  }
  function linkLabel(topo, link) {
    const ends = topo.links ? topo.links[link] : null;
    return ends ? ends.map((e) => e.replace(":", ".")).join(" ↔ ") : link;
  }
  function chip(text, cls) {
    const span = document.createElement("span");
    span.className = "chip " + (cls || "");
    span.textContent = text;
    return span;
  }

  function renderSwitchTables(payload) {
    const container = el("switch-tables");
    container.innerHTML = "";
    const st = payload.state;
    payload.topology.switches.forEach((name) => {
      const info = st.switches[name];
      const block = document.createElement("div");
      block.className = "switch-block";
      const head = document.createElement("div");
      head.className = "sw-head";
      head.innerHTML = `<span>${name}</span><span class="muted">入 ${info.frames_in} / 出 ${info.frames_out} / 泛洪 ${info.floods}</span>`;
      block.appendChild(head);

      const ports = document.createElement("div");
      ports.className = "port-list";
      info.ports.forEach((p) => {
        const pill = document.createElement("span");
        pill.className = "port-pill " + p.state.toLowerCase();
        pill.textContent = `${p.port} · ${p.state}`;
        pill.title = p.link ? `链路 ${p.link}` : "终端接入";
        ports.appendChild(pill);
      });
      block.appendChild(ports);

      const mac = document.createElement("div");
      mac.className = "mac-list";
      if (!info.mac_table.length) {
        const empty = document.createElement("div");
        empty.className = "mac-empty";
        empty.textContent = "MAC 表为空";
        mac.appendChild(empty);
      }
      info.mac_table.forEach((entry) => {
        const row = document.createElement("div");
        row.className = "mac-row";
        const macSpan = document.createElement("span");
        macSpan.textContent = `${entry.mac} → ${entry.port}`;
        const flag = document.createElement("span");
        flag.className = entry.valid ? "valid" : "stale";
        flag.textContent = entry.valid ? `epoch ${entry.epoch}` : `过期 epoch ${entry.epoch}`;
        row.appendChild(macSpan);
        row.appendChild(flag);
        mac.appendChild(row);
      });
      block.appendChild(mac);

      const epoch = document.createElement("div");
      epoch.className = "epoch-note";
      epoch.textContent = `当前 learning epoch = ${st.learning_epoch}`;
      block.appendChild(epoch);

      container.appendChild(block);
    });
  }

  function renderHistory(payload) {
    const tbody = el("history-body");
    tbody.innerHTML = "";
    const history = payload.state.history;
    if (!history.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "muted";
      td.textContent = "还没有发送过帧。";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    history.forEach((f) => {
      const tr = document.createElement("tr");
      const cells = [
        `#${f.frame_id}`,
        `${f.src} → ${f.dst || "广播"}`,
        f.dst === null
          ? `泛洪 → ${f.delivered_to.join("、") || "无"}`
          : (f.path.length ? f.path.join(" → ") : "无路径"),
        f.flood_switches.length ? f.flood_switches.join(", ") : "—",
        f.dst === null ? `${f.target_receptions} 终端` : String(f.target_receptions),
        f.unreachable_reason ? "不可达" : "已送达",
      ];
      cells.forEach((v) => {
        const td = document.createElement("td");
        td.textContent = v;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  function render(payload) {
    lastPayload = payload;
    state.latest = payload;
    modeBadge(payload);
    renderLinkControls(payload);
    drawTopology(payload, state.viewFrame);
    renderFrame(state.viewFrame);
    renderSwitchTables(payload);
    renderHistory(payload);
    renderLoopBadge(payload.state);
  }

  // ---------------------------------------------------------------- network
  async function api(method, path, body) {
    const opts = { method, headers: { "Content-Type": "application/json" } };
    if (body !== undefined) opts.body = JSON.stringify(body);
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({ ok: false, error: "响应解析失败" }));
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function showError(message) {
    const box = el("send-error");
    box.hidden = !message;
    box.textContent = message || "";
  }

  function setBusy(busy) {
    el("btn-drill").disabled = busy;
    el("btn-reset").disabled = busy;
    el("btn-send").disabled = busy;
  }

  async function sendFrame() {
    showError("");
    setBusy(true);
    try {
      const src = el("src-select").value;
      const dst = el("dst-select").value;
      const type = el("type-select").value;
      const payload = await api("POST", "/api/frames", { src, dst, type });
      state.viewFrame = payload.frame;
      render(payload);
      highlightFrameOnSvg(payload.frame);
    } catch (err) {
      showError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function highlightFrameOnSvg(frame) {
    // Re-draw with frame overlay; drawTopology already uses state.viewFrame.
    drawTopology(lastPayload, frame);
    const svg = el("topology");
    const active = svg.querySelectorAll(".link.active");
    active.forEach((line, i) => {
      line.style.filter = "drop-shadow(0 0 6px rgba(34,197,94,.9))";
      line.style.opacity = 0;
      line.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: 350, delay: i * 60, fill: "forwards" });
    });
  }

  async function cutLink(link) {
    showError("");
    setBusy(true);
    try {
      const payload = await api("POST", `/api/links/${link}/cut`);
      state.viewFrame = null;
      render(payload);
    } catch (err) {
      showError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function restoreLink(link) {
    showError("");
    setBusy(true);
    try {
      const payload = await api("POST", `/api/links/${link}/restore`);
      state.viewFrame = null;
      render(payload);
    } catch (err) {
      showError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function resetDrill() {
    showError("");
    setBusy(true);
    try {
      const payload = await api("POST", "/api/reset");
      state.viewFrame = null;
      el("drill-steps").innerHTML = "";
      el("drill-steps").hidden = true;
      el("drill-empty").hidden = false;
      el("drill-summary").hidden = true;
      render(payload);
    } catch (err) {
      showError(err.message);
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------------------------------------------- drill
  function verdicts(step) {
    const f = step.frame;
    if (step.name === "both-cut") {
      const ok = f.unreachable_reason !== null && f.target_receptions === 0;
      return [{ ok, text: ok ? "正确判定不可达" : "未正确判定不可达" }];
    }
    const checks = [
      { ok: f.target_receptions === 1, text: f.target_receptions === 1 ? "目标恰好收到 1 次" : `目标收到 ${f.target_receptions} 次` },
    ];
    const staleLive = f.stale_entries.filter((e) => e.port_state === "FORWARDING");
    if (step.name !== "baseline") {
      checks.push({
        ok: staleLive.length > 0 ? true : f.stale_entries.length > 0,
        text: staleLive.length
          ? `${staleLive.length} 条旧表项端口仍通却未被跟随`
          : (f.stale_entries.length ? "旧表项端口已断" : "无旧表项（表已被刷新）"),
      });
    }
    return checks;
  }

  function renderLoopBadge(st) {
    const audit = st.loop_audit;
    const eln = el("loop-badge");
    eln.hidden = false;
    eln.className = "badge small-badge" + (audit.loop_free ? "" : " fail");
    eln.textContent = audit.loop_free
      ? `无环路 · 活动交换机链路 ${audit.active_switch_edges.join(" + ")}`
      : "检测到环路";
  }

  function renderDrill(data) {
    const list = el("drill-steps");
    list.innerHTML = "";
    list.hidden = false;
    el("drill-empty").hidden = true;
    let allPass = true;
    const summary = el("drill-summary");
    data.steps.forEach((step, index) => {
      const checks = verdicts(step);
      const pass = checks.every((c) => c.ok);
      allPass = allPass && pass;
      const li = document.createElement("li");
      li.className = pass ? "pass" : "fail";
      li.dataset.step = step.name;
      li.title = "点击在拓扑图上回看该步骤的帧";
      li.style.cursor = "pointer";
      li.addEventListener("click", () => {
        const frame = step.frame;
        state.viewFrame = {
          frame_id: frame.frame_id,
          src: frame.src,
          dst: frame.dst,
          path: frame.path,
          target_routes: frame.target_routes,
          target_receptions: frame.target_receptions,
          delivered_to: frame.delivered_to,
          flood_links: frame.flood_links,
          flood_switches: frame.flood_switches,
          flood_ports: [],
          blocked_ports: [],
          down_ports: [],
          stale_entries: frame.stale_entries,
          loops_prevented: frame.loops_prevented,
          unreachable_reason: frame.unreachable_reason,
          hops: [],
          replay: true,
        };
        drawTopology(lastPayload, state.viewFrame);
        renderFrame(state.viewFrame);
        el("result-card").scrollIntoView({ behavior: "smooth", block: "start" });
      });
      const head = document.createElement("div");
      head.className = "step-head";
      const title = document.createElement("span");
      title.textContent = `${index + 1}. ${STEP_NAMES[step.name] || step.name}`;
      const badge = document.createElement("span");
      badge.className = "step-verdict " + (pass ? "pass" : "fail");
      badge.textContent = pass ? "PASS" : "FAIL";
      head.appendChild(title);
      head.appendChild(badge);
      li.appendChild(head);

      const desc = document.createElement("div");
      desc.className = "step-desc";
      desc.textContent = `${step.description} · 帧 #${step.frame.frame_id}`;
      li.appendChild(desc);

      const meta = document.createElement("div");
      meta.className = "step-meta";
      checks.forEach((c) => meta.appendChild(chip(c.text, c.ok ? "path" : "down")));
      meta.appendChild(chip(`路径 ${step.frame.path.length ? step.frame.path.join(" → ") : "无"}`, step.frame.path.length ? "" : "down"));
      meta.appendChild(chip(`泛洪 ${step.frame.flood_switches.join(",") || "无"}`, "flood"));
      if (step.frame.unreachable_reason) meta.appendChild(chip(step.frame.unreachable_reason, "down"));
      li.appendChild(meta);
      list.appendChild(li);
    });
    summary.hidden = false;
    summary.className = "badge small-badge" + (allPass ? "" : " fail");
    summary.textContent = allPass ? "全部通过" : "存在未通过项";
    if (data.steps.length) {
      const last = data.steps[data.steps.length - 1].frame;
      el("metric-loop").textContent = "自测脚本已逐帧校验";
    }
  }

  async function runDrill() {
    showError("");
    setBusy(true);
    try {
      const data = await api("POST", "/api/drill");
      state.viewFrame = null;
      render({ state: data.state, topology: data.topology });
      renderDrill(data);
    } catch (err) {
      showError(err.message);
    } finally {
      setBusy(false);
    }
  }

  // ---------------------------------------------------------------- wiring
  document.addEventListener("DOMContentLoaded", async () => {
    el("btn-send").addEventListener("click", sendFrame);
    el("btn-drill").addEventListener("click", runDrill);
    el("btn-reset").addEventListener("click", resetDrill);
    document.querySelectorAll("[data-cut]").forEach((btn) =>
      btn.addEventListener("click", () => cutLink(btn.dataset.cut)));
    document.querySelectorAll("[data-restore]").forEach((btn) =>
      btn.addEventListener("click", () => restoreLink(btn.dataset.restore)));

    // Keep source and destination from being the same in the UI.
    const srcSel = el("src-select");
    const dstSel = el("dst-select");
    function syncDst() {
      Array.from(dstSel.options).forEach((opt) => {
        opt.disabled = opt.value === srcSel.value;
      });
      if (dstSel.value === srcSel.value) {
        const alt = Array.from(dstSel.options).find((o) => o.value !== srcSel.value);
        if (alt) dstSel.value = alt.value;
      }
    }
    srcSel.addEventListener("change", syncDst);
    syncDst();

    try {
      const payload = await api("GET", "/api/state");
      render(payload);
    } catch (err) {
      showError(`初始化失败：${err.message}`);
    }
  });
})();
