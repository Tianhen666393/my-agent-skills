// 嘉立创 EDA 专业版（JLCEDA Pro >= V4.1.70）只读静态质检脚本（原理图 + PCB 双模自动识别）
// 补足官方 DRC 盲区：覆盖原理图 11 项拓扑/可读性巡检与 PCB 11 项几何/丝印/铺铜/地孔巡检。
// 用法：cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <本脚本正斜杠路径> 2>&1"

const GND_NET_RE = /^(GND|AGND|DGND|PGND|GNDA|GNDD|EARTH)$/i;
const PWR_NET_RE = /(vcc|vdd|3v3|5v|12v|vbat|vbus|vsys|\+)/i;

function safeCall(fn, fallback, limitations, label) {
  try {
    return fn();
  } catch (err) {
    limitations.push(`${label}: ${String(err?.message || err)}`);
    return fallback;
  }
}

function ptKey(x, y) {
  return `${Math.round(Number(x) * 100) / 100},${Math.round(Number(y) * 100) / 100}`;
}

function pointToSegDist(px, py, x1, y1, x2, y2) {
  const vx = x2 - x1;
  const vy = y2 - y1;
  const l2 = vx * vx + vy * vy;
  if (l2 < 1e-9) return Math.hypot(px - x1, py - y1);
  const u = Math.max(0, Math.min(1, ((px - x1) * vx + (py - y1) * vy) / l2));
  return Math.hypot(px - (x1 + u * vx), py - (y1 + u * vy));
}

function extractWireSegments(rawLine) {
  // 兼容 [[x1,y1],[x2,y2],...] 或 [x1,y1,x2,y2,...] 两种官方折线数组结构
  if (!Array.isArray(rawLine) || rawLine.length === 0) return [];
  const pts = [];
  if (Array.isArray(rawLine[0])) {
    for (const p of rawLine) {
      if (Array.isArray(p) && p.length >= 2) pts.push([Number(p[0]), Number(p[1])]);
    }
  } else {
    for (let i = 0; i + 1 < rawLine.length; i += 2) {
      pts.push([Number(rawLine[i]), Number(rawLine[i + 1])]);
    }
  }
  const segs = [];
  for (let i = 0; i + 1 < pts.length; i++) {
    segs.push([pts[i], pts[i + 1]]);
  }
  return segs;
}

function estimatePadHalfExtentMil(pad) {
  // 解析官方 pad tuple（如 ['ELLIPSE', w, h] / ['RECT', w, h, r] / ['OVAL', w, h]），并按旋转角估算轴对齐半宽半高
  const shape = typeof pad.getState_Pad === 'function' ? pad.getState_Pad() : null;
  let w = 20;
  let h = 20;
  let precise = false;
  if (Array.isArray(shape) && shape.length >= 3) {
    const kind = String(shape[0] || '').toUpperCase();
    if (kind === 'ELLIPSE' || kind === 'RECT' || kind === 'OVAL' || kind === 'ROUND') {
      const sw = Number(shape[1]);
      const sh = Number(shape[2]);
      if (Number.isFinite(sw) && Number.isFinite(sh) && sw > 0 && sh > 0) {
        w = sw;
        h = sh;
        precise = true;
      }
    }
  }
  const rot = (((Number(pad.getState_Rotation?.() || 0) % 180) + 180) % 180);
  const rad = (rot * Math.PI) / 180;
  const c = Math.abs(Math.cos(rad));
  const s = Math.abs(Math.sin(rad));
  return {
    hx: (w * c + h * s) / 2,
    hy: (w * s + h * c) / 2,
    precise,
  };
}

function addFinding(findings, severity, rule, message, meta = undefined) {
  const item = { severity, rule, message };
  if (meta) item.meta = meta;
  findings.push(item);
}

async function lintSchematic(docInfo) {
  const findings = [];
  const limitations = [];

  const allComps = (await eda.sch_PrimitiveComponent.getAll()) || [];
  const allWires = (await eda.sch_PrimitiveWire.getAll()) || [];

  const parts = [];
  const flags = [];
  for (const c of allComps) {
    const ctype = String(c.getState_ComponentType?.() || '').toLowerCase();
    const pid = c.getState_PrimitiveId();
    const x = Number(c.getState_X());
    const y = Number(c.getState_Y());
    const rot = Number(c.getState_Rotation?.() || 0);
    const des = String(c.getState_Designator?.() || '');
    const net = String(c.getState_Net?.() || '');
    const subPart = String(c.getState_SubPartName?.() || '');
    const uid = String(c.getState_UniqueId?.() || '');
    if (ctype === 'part') {
      const pins = (await safeCall(() => eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(pid), [], limitations, `getAllPins(${des || pid})`)) || [];
      parts.push({ pid, x, y, rot, des, subPart, uid, pins });
    } else if (ctype === 'netflag' || ctype === 'netport') {
      flags.push({ pid, ctype, x, y, rot, net });
    }
  }

  // 1. 构建导线拓扑端点索引，同时捕捉零长度导线
  const wireAdj = new Map(); // ptKey -> Set<ptKey>
  const wireDeg = new Map(); // ptKey -> number
  const wireSegs = [];
  for (const w of allWires) {
    const wid = w.getState_PrimitiveId();
    const segs = extractWireSegments(w.getState_Line?.());
    for (const [a, b] of segs) {
      if (Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-4) {
        addFinding(findings, 'error', 'zero_wire', `导线 ${wid} @(${a[0]}, ${a[1]}) 长度为 0（DRC 会报错）`, { pid: wid, at: a });
        continue;
      }
      const ka = ptKey(a[0], a[1]);
      const kb = ptKey(b[0], b[1]);
      if (!wireAdj.has(ka)) wireAdj.set(ka, new Set());
      if (!wireAdj.has(kb)) wireAdj.set(kb, new Set());
      wireAdj.get(ka).add(kb);
      wireAdj.get(kb).add(ka);
      wireDeg.set(ka, (wireDeg.get(ka) || 0) + 1);
      wireDeg.set(kb, (wireDeg.get(kb) || 0) + 1);
      wireSegs.push([a, b, ka, kb]);
    }
  }

  // 2. 引脚索引、重复位号与 5-grid 核验
  const pinAt = new Map(); // ptKey -> [{ label, des, pinNum, pinName, x, y, noConnected, isIc }]
  const partCountByKey = new Map();
  let totalPins = 0;
  for (const p of parts) {
    if (p.des && !p.des.endsWith('?')) {
      const k = `${p.des}::${p.subPart}`;
      partCountByKey.set(k, (partCountByKey.get(k) || 0) + 1);
    }
    if (Math.abs(p.x % 5) > 0.01 || Math.abs(p.y % 5) > 0.01) {
      addFinding(findings, 'info', 'off_grid', `器件 ${p.des || p.pid} @(${p.x}, ${p.y}) 不在 5 raw 标准网格上`);
    }
    const isIc = p.pins.length > 4;
    for (const pin of p.pins) {
      totalPins++;
      const px = Number(pin.getState_X());
      const py = Number(pin.getState_Y());
      const pnum = String(pin.getState_PinNumber?.() || '');
      const pname = String(pin.getState_PinName?.() || '');
      const nc = Boolean(pin.getState_NoConnected?.());
      const k = ptKey(px, py);
      if (!pinAt.has(k)) pinAt.set(k, []);
      pinAt.get(k).push({ label: `${p.des}.${pnum}(${pname})`, des: p.des, pinNum: pnum, pinName: pname, x: px, y: py, noConnected: nc, isIc });
    }
  }
  for (const [k, cnt] of partCountByKey.entries()) {
    if (cnt > 1) {
      const [des, sub] = k.split('::');
      addFinding(findings, 'error', 'dup_designator', `同页存在重复位号 ${des}${sub ? ` (子件 ${sub})` : ''} 共 ${cnt} 次`);
    }
  }

  // 3. 网络标识压脚 (DRC fatal)、悬空标识与网格检查
  const flagAt = new Map();
  for (const f of flags) {
    const k = ptKey(f.x, f.y);
    flagAt.set(k, f);
    if (pinAt.has(k)) {
      addFinding(findings, 'error', 'flag_on_pin', `${f.ctype} '${f.net}' @(${f.x}, ${f.y}) 与引脚 ${pinAt.get(k)[0].label} 直接重叠（易触发 DRC fatal，须经非零短线连接）`, { net: f.net, at: [f.x, f.y] });
    }
    if (!wireAdj.has(k) && !pinAt.has(k)) {
      addFinding(findings, 'warning', 'flag_no_wire', `${f.ctype} '${f.net}' @(${f.x}, ${f.y}) 悬空，未连接任何导线`);
    }
    if (Math.abs(f.x % 5) > 0.01 || Math.abs(f.y % 5) > 0.01) {
      addFinding(findings, 'info', 'off_grid', `${f.ctype} '${f.net}' @(${f.x}, ${f.y}) 不在 5 raw 标准网格上`);
    }
  }

  // 4. 悬空引脚 & 空连导线端点
  for (const [k, plist] of pinAt.entries()) {
    for (const pin of plist) {
      if (!pin.noConnected && !wireAdj.has(k) && !flagAt.has(k) && plist.length === 1) {
        addFinding(findings, 'warning', 'floating_pin', `引脚 ${pin.label} @(${pin.x}, ${pin.y}) 悬空（无导线/标识且未标 NC）`);
      }
    }
  }
  for (const [k, dgr] of wireDeg.entries()) {
    if (dgr === 1 && !pinAt.has(k) && !flagAt.has(k)) {
      addFinding(findings, 'error', 'dangling_wire', `导线端点 @(${k}) 空连（degree=1 且无引脚/标识）`);
    }
  }

  // 5. Union-Find 追踪单脚孤网、去耦距离与过度按名接线（SOP 规模阈值：>= 30 引脚）
  const parent = new Map();
  function ufind(x) {
    if (!parent.has(x)) parent.set(x, x);
    let r = x;
    while (parent.get(r) !== r) r = parent.get(r);
    let cur = x;
    while (parent.get(cur) !== r) {
      const nxt = parent.get(cur);
      parent.set(cur, r);
      cur = nxt;
    }
    return r;
  }
  function uunion(a, b) {
    parent.set(ufind(a), ufind(b));
  }
  for (const [, , ka, kb] of wireSegs) uunion(ka, kb);
  for (const k of pinAt.keys()) ufind(k);
  for (const k of flagAt.keys()) ufind(k);

  const compMembers = new Map();
  for (const k of parent.keys()) {
    const r = ufind(k);
    if (!compMembers.has(r)) compMembers.set(r, { pins: [], flags: [], pts: [] });
    const bucket = compMembers.get(r);
    if (pinAt.has(k)) {
      for (const p of pinAt.get(k)) {
        bucket.pins.push(p);
        bucket.pts.push([p.x, p.y]);
      }
    }
    if (flagAt.has(k)) {
      const f = flagAt.get(k);
      bucket.flags.push(f.net);
      bucket.pts.push([f.x, f.y]);
    }
  }

  const icPowerPinPts = [];
  for (const m of compMembers.values()) {
    if (m.pins.length === 1 && m.flags.length === 0 && wireAdj.has(ptKey(m.pins[0].x, m.pins[0].y))) {
      addFinding(findings, 'warning', 'single_pin_net', `引脚 ${m.pins[0].label} 仅连到无命名孤立导线（实质空连）`);
    }
    const isPwrNet = m.flags.some(n => PWR_NET_RE.test(n) && !GND_NET_RE.test(n));
    if (isPwrNet) {
      for (const p of m.pins) {
        if (p.isIc) icPowerPinPts.push([p.x, p.y]);
      }
    }
  }

  if (totalPins >= 30) {
    // 过度按名接线：违背同功能区物理导线直连铁律
    const ratio = flags.length / totalPins;
    if (ratio > 0.6) {
      addFinding(findings, 'warning', 'flag_density', `标识/端口密度过高 (${flags.length}/${totalPins} = ${(ratio * 100).toFixed(0)}% > 60%)，同功能区应改用正交物理导线直连`);
    }
    // 短信号网拆成分散标签
    const sigByName = new Map();
    for (const m of compMembers.values()) {
      for (const fn of new Set(m.flags)) {
        if (!fn || PWR_NET_RE.test(fn) || GND_NET_RE.test(fn)) continue;
        if (!sigByName.has(fn)) sigByName.set(fn, { pins: new Set(), pts: [], roots: new Set() });
        const item = sigByName.get(fn);
        for (const p of m.pins) item.pins.add(p.label);
        for (const pt of m.pts) item.pts.push(pt);
        item.roots.add(m);
      }
    }
    for (const [netName, info] of sigByName.entries()) {
      if (info.roots.size >= 2 && info.pins.size >= 2 && info.pins.size <= 3 && info.pts.length >= 2) {
        const xs = info.pts.map(p => p[0]);
        const ys = info.pts.map(p => p[1]);
        const span = (Math.max(...xs) - Math.min(...xs)) + (Math.max(...ys) - Math.min(...ys));
        if (span < 250) {
          addFinding(findings, 'warning', 'local_net_as_flag', `短距信号网 '${netName}' (${info.pins.size} 脚, 跨度 ${span.toFixed(0)} raw < 250) 使用分散标签，建议改本地直连导线`);
        }
      }
    }
    // 去耦电容距 IC 电源引脚过远 + 输出原理图归属表（三阶段闭环的阶段 1）
    const decouplingMap = [];
    if (icPowerPinPts.length > 0) {
      // 同时收集带标签的 IC 电源引脚，便于精确指明归属
      const icPowerPinInfo = [];
      for (const p of parts) {
        if (!/^U\d+$/i.test(p.des) || p.pins.length < 4) continue;
        for (const pin of p.pins) {
          const pname = String(pin.getState_PinName?.() || '');
          const pnum = String(pin.getState_PinNumber?.() || '');
          const r = ufind(ptKey(pin.getState_X(), pin.getState_Y()));
          const m = compMembers.get(r);
          const pwrNet = m ? (m.flags.find(n => PWR_NET_RE.test(n) && !GND_NET_RE.test(n)) || '') : '';
          if (PWR_NET_RE.test(pname) || pwrNet) {
            icPowerPinInfo.push({ ic: p.des, pin: pnum, name: pname, net: pwrNet, x: Number(pin.getState_X()), y: Number(pin.getState_Y()) });
          }
        }
      }
      for (const p of parts) {
        if (!/^C\d+$/i.test(p.des) || p.pins.length !== 2) continue;
        let capPwrNet = '';
        for (const pin of p.pins) {
          const r = ufind(ptKey(pin.getState_X(), pin.getState_Y()));
          const m = compMembers.get(r);
          const hit = m ? m.flags.find(n => PWR_NET_RE.test(n) && !GND_NET_RE.test(n)) : '';
          if (hit) { capPwrNet = hit; break; }
        }
        if (!capPwrNet) continue;
        const cands = icPowerPinInfo
          .filter(ip => !ip.net || ip.net === capPwrNet)
          .map(ip => ({ ...ip, d: Math.abs(p.x - ip.x) + Math.abs(p.y - ip.y) }))
          .sort((a, b) => a.d - b.d);
        const best = cands[0];
        const dmin = best ? best.d : 9999;
        decouplingMap.push({
          cap: p.des,
          net: capPwrNet,
          assignedIcPin: dmin <= 120 && best ? `${best.ic}.${best.pin}(${best.name})` : 'UNASSIGNED',
          distRaw: Number(dmin.toFixed(0)),
        });
        if (dmin > 120) {
          addFinding(findings, 'warning', 'decap_far', `去耦电容 ${p.des} (${capPwrNet}) 距最近 IC 电源脚 ${dmin.toFixed(0)} raw (> 120)，严禁排成一排孤立挂标签，请就近移至对应芯片电源脚旁直连`, { cap: p.des, net: capPwrNet, distRaw: Number(dmin.toFixed(0)) });
        }
      }
    }

    // 4. 原理图碰撞与重叠审计：元件/符号重叠、GND/Power 反向扎线、参数文字与下方网络标签叠字
    // 4a. 电源/地符号反向扎进导线 (sch_flag_backwards)
    // 经实机高清图实测确认的 getState_Rotation() 视觉主体朝向（从锚点指向符号横杠/主体外伸方向）：
    // Ground: rot=0 朝下 (0,-1)；rot=90 朝右 (+1,0)；rot=180 朝上 (0,+1)；rot=270 朝左 (-1,0)
    // Power:  rot=0 朝上 (0,+1)；rot=90 朝左 (-1,0)；rot=180 朝下 (0,-1)；rot=270 朝右 (+1,0)
    // 注意：createNetFlag 传入角度与 getState_Rotation() 互为 (360 - r) % 360，此处基于落盘后的 getState_Rotation() 判定！
    const gndBodyDir = { 0: [0, -1], 90: [1, 0], 180: [0, 1], 270: [-1, 0] };
    const pwrBodyDir = { 0: [0, 1], 90: [-1, 0], 180: [0, -1], 270: [1, 0] };
    for (const fl of flags) {
      if (fl.ctype !== 'netflag') continue;
      const r = ((Math.round(fl.rot / 90) * 90) % 360 + 360) % 360;
      const isGnd = GND_NET_RE.test(fl.net);
      const [bodyX, bodyY] = (isGnd ? gndBodyDir[r] : pwrBodyDir[r]) || [0, isGnd ? -1 : 1];
      const fk = ptKey(fl.x, fl.y);
      const connectedWires = wireSegs.filter(([a, b]) => ptKey(a[0], a[1]) === fk || ptKey(b[0], b[1]) === fk);
      for (const [a, b] of connectedWires) {
        const other = ptKey(a[0], a[1]) === fk ? b : a;
        const dx = other[0] - fl.x, dy = other[1] - fl.y;
        const l = Math.hypot(dx, dy);
        if (l < 1) continue;
        const dot = (dx / l) * bodyX + (dy / l) * bodyY;
        if (dot > 0.7) {
          addFinding(findings, 'warning', 'sch_flag_backwards', `电源/地符号 '${fl.net}' @(${fl.x}, ${fl.y}) rot=${r}° 朝向反向，符号本体扎进了相连导线内部，请旋转 180° 外伸`, { pid: fl.pid, net: fl.net, x: fl.x, y: fl.y, rot: r });
          break;
        }
      }
    }

    // 4b. 2 脚中小元件与相邻电源/地符号或其他元件碰撞重叠 (sch_symbol_overlap)
    const smallParts = parts.filter(p => p.pins.length === 2);
    for (const p of smallParts) {
      const pxs = p.pins.map(pin => Number(pin.getState_X()));
      const pys = p.pins.map(pin => Number(pin.getState_Y()));
      const isHoriz = Math.abs(pxs[0] - pxs[1]) >= Math.abs(pys[0] - pys[1]);
      // 估算 2 脚阻容本体包围盒（含极板/图形）
      const hx = isHoriz ? 16 : 10;
      const hy = isHoriz ? 12 : 16;
      for (const fl of flags) {
        if (fl.ctype !== 'netflag') continue;
        // 跳过刚好接在元件自身引脚末端的符号（仅查非直连撞体或过近重叠）
        const dx = Math.abs(fl.x - p.x);
        const dy = Math.abs(fl.y - p.y);
        if (dx < hx + 10 && dy < hy + 6) {
          addFinding(findings, 'warning', 'sch_symbol_overlap', `元件 ${p.des} @(${p.x}, ${p.y}) 与电源/地符号 '${fl.net}' @(${fl.x}, ${fl.y}) 间距过近发生图形重叠（dx=${dx.toFixed(0)}, dy=${dy.toFixed(0)}）`, { des: p.des, flagNet: fl.net, x: p.x, y: p.y, fx: fl.x, fy: fl.y });
        }
      }
    }

    // 4c. 水平元件默认下方文字与相邻下方导线/网络标签叠字 (sch_text_overlap)
    const netLabels = await safeCall(() => eda.sch_PrimitiveText?.getAll?.(), [], limitations, 'sch_PrimitiveText.getAll') || [];
    for (const p of smallParts) {
      const pxs = p.pins.map(pin => Number(pin.getState_X()));
      const pys = p.pins.map(pin => Number(pin.getState_Y()));
      const isHoriz = Math.abs(pxs[0] - pxs[1]) >= Math.abs(pys[0] - pys[1]);
      if (!isHoriz) continue;
      // 水平 2 脚器件若紧上方/紧下方 15~25 raw 处有水平信号导线（常见于 10 raw 脚距 IC 旁边），默认下方参数文字极易与下方网络标签叠字
      const closeBelowWire = wireSegs.some(([a, b]) => {
        if (Math.abs(a[1] - b[1]) > 1) return false; // 仅查水平信号线
        const wy = a[1];
        const minX = Math.min(a[0], b[0]), maxX = Math.max(a[0], b[0]);
        return wy < p.y - 5 && wy >= p.y - 25 && maxX >= p.x - 15 && minX <= p.x + 25;
      });
      if (closeBelowWire) {
        addFinding(findings, 'warning', 'sch_text_overlap', `水平元件 ${p.des} @(${p.x}, ${p.y}) 下方紧邻水平信号线（距 <= 25 raw），下方参数文字易与网络标签叠字，建议将位号与参数值统一上移至元件上方水平并排`, { des: p.des, x: p.x, y: p.y });
      }
    }

  return buildResult('schematic', docInfo, {
    parts: parts.length,
    flags: flags.length,
    wires: allWires.length,
    totalPins,
    decouplingMap,
  }, findings, limitations);
  }

  return buildResult('schematic', docInfo, {
    parts: parts.length,
    flags: flags.length,
    wires: allWires.length,
    totalPins,
  }, findings, limitations);
}

async function lintPcb(docInfo) {
  const findings = [];
  const limitations = [];

  const comps = (await safeCall(() => eda.pcb_PrimitiveComponent.getAll(), [], limitations, 'pcb_PrimitiveComponent.getAll')) || [];
  const lines = (await safeCall(() => eda.pcb_PrimitiveLine.getAll(), [], limitations, 'pcb_PrimitiveLine.getAll')) || [];
  const vias = (await safeCall(() => eda.pcb_PrimitiveVia.getAll(), [], limitations, 'pcb_PrimitiveVia.getAll')) || [];
  const pours = (await safeCall(() => eda.pcb_PrimitivePour.getAll(), [], limitations, 'pcb_PrimitivePour.getAll')) || [];
  const strings = (await safeCall(() => eda.pcb_PrimitiveString.getAll(), [], limitations, 'pcb_PrimitiveString.getAll')) || [];
  const attrs = (await safeCall(() => eda.pcb_PrimitiveAttribute.getAll(), [], limitations, 'pcb_PrimitiveAttribute.getAll')) || [];
  const layers = (await safeCall(() => eda.pcb_Layer.getAllLayers(), [], limitations, 'pcb_Layer.getAllLayers')) || [];

  // 1. 采集全部焊盘及器件层映射
  const compById = new Map();
  const pads = [];
  for (const c of comps) {
    const cid = c.getState_PrimitiveId();
    const des = String(c.getState_Designator?.() || '');
    const clayer = Number(c.getState_Layer?.() || 1);
    compById.set(cid, { pid: cid, des, layer: clayer });
    const cpads = (await safeCall(() => eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid), [], limitations, `getPads(${des || cid})`)) || [];
    for (const pad of cpads) {
      const px = Number(pad.getState_X());
      const py = Number(pad.getState_Y());
      const pnum = String(pad.getState_PadNumber?.() || '');
      const pnet = String(pad.getState_Net?.() || '');
      const player = Number(pad.getState_Layer?.() || clayer);
      const { hx, hy, precise } = estimatePadHalfExtentMil(pad);
      const isThrough = player === 12; // 嘉立创 Multi-Layer = 12
      pads.push({ des, pnum, label: `${des}.${pnum}`, net: pnet, layer: player, isThrough, x: px, y: py, hx, hy, precise });
    }
  }

  // 2. 过孔索引与盘中孔（Via-in-Pad）硬检
  const viaList = vias.map(v => ({
    pid: v.getState_PrimitiveId(),
    net: String(v.getState_Net?.() || ''),
    x: Number(v.getState_X()),
    y: Number(v.getState_Y()),
    dia: Number(v.getState_Diameter?.() || 24),
    drill: Number(v.getState_HoleDiameter?.() || 12),
  }));

  for (const pad of pads) {
    if (pad.isThrough) continue;
    for (const v of viaList) {
      const vr = v.dia / 2;
      const dx = Math.max(0, Math.abs(v.x - pad.x) - pad.hx);
      const dy = Math.max(0, Math.abs(v.y - pad.y) - pad.hy);
      // 过孔外径侵入贴片 SMD 焊盘边缘（未留阻焊桥）即判盘中孔
      if (Math.hypot(dx, dy) < vr - 0.5) {
        addFinding(findings, 'error', 'via_in_pad', `贴片焊盘 ${pad.label} (${pad.net || '无网'}) 存在盘中孔 ${v.pid} @(${v.x.toFixed(1)}, ${v.y.toFixed(1)} mil)`, { pad: pad.label, viaId: v.pid });
      }
    }
  }

  // 3. 接地 SMD 焊盘 <= 1.8 mm (70.87 mil) 就近地孔审计（与 KiCad 侧口径完全一致）
  const MAX_GND_DIST_MIL = 70.87;
  let totalGndSmd = 0;
  let farGndSmd = 0;
  const gndViasByNet = new Map();
  for (const v of viaList) {
    if (GND_NET_RE.test(v.net)) {
      if (!gndViasByNet.has(v.net)) gndViasByNet.set(v.net, []);
      gndViasByNet.get(v.net).push([v.x, v.y]);
    }
  }
  const gndPthByNet = new Map();
  for (const p of pads) {
    if (p.isThrough && GND_NET_RE.test(p.net)) {
      if (!gndPthByNet.has(p.net)) gndPthByNet.set(p.net, []);
      gndPthByNet.get(p.net).push([p.x, p.y]);
    }
  }
  for (const p of pads) {
    if (p.isThrough || !GND_NET_RE.test(p.net)) continue;
    totalGndSmd++;
    const cands = [...(gndViasByNet.get(p.net) || []), ...(gndPthByNet.get(p.net) || [])];
    const minDist = cands.length > 0 ? Math.min(...cands.map(([vx, vy]) => Math.hypot(vx - p.x, vy - p.y))) : 9999;
    if (minDist > MAX_GND_DIST_MIL) {
      farGndSmd++;
      addFinding(findings, 'warning', 'gnd_smd_far_via', `接地 SMD 焊盘 ${p.label} (${p.net}) 距最近同网地孔 ${(minDist * 0.0254).toFixed(2)} mm > 1.80 mm`);
    }
  }

  // 4. 走线几何审计：<120° 锐角/直角、非 0/45/90/135° 斜线、悬空死端、穿焊盘、孤立铜岛
  const copperLines = [];
  const nodeDirs = new Map(); // layer|net|pt -> [{ux, uy, pid}]
  for (const ln of lines) {
    const layer = Number(ln.getState_Layer?.() || 0);
    // 仅审计铜层：TOP=1, BOTTOM=2, 内层 >= 15（跳过丝印 3/4、板框 11 等非铜层）
    if (layer !== 1 && layer !== 2 && layer < 15) continue;
    const pid = ln.getState_PrimitiveId();
    const net = String(ln.getState_Net?.() || '');
    const x1 = Number(ln.getState_StartX());
    const y1 = Number(ln.getState_StartY());
    const x2 = Number(ln.getState_EndX());
    const y2 = Number(ln.getState_EndY());
    const len = Math.hypot(x2 - x1, y2 - y1);
    if (len < 0.05) continue;
    const lineWidth = Number(ln.getState_LineWidth?.() || 0);
    copperLines.push({ pid, layer, net, x1, y1, x2, y2, len, lineWidth });

    // 非 0/45/90/135° 任意角度斜线检查（容忍 2° 浮点/短线误差）
    if (len >= 5.0) {
      const ang = (((Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI) % 180 + 180) % 180;
      const mod45 = ang % 45;
      const dev = Math.min(mod45, 45 - mod45);
      if (dev > 2.0) {
        addFinding(findings, 'warning', 'non_orthogonal', `走线 ${pid} (${net || '无网'}, L${layer}) 偏离 0/45/90° 栅格 ${dev.toFixed(1)}°`, { pid, layer, net });
      }
    }

    const ux = (x2 - x1) / len;
    const uy = (y2 - y1) / len;
    const k1 = `${layer}|${net}|${ptKey(x1, y1)}`;
    const k2 = `${layer}|${net}|${ptKey(x2, y2)}`;
    if (!nodeDirs.has(k1)) nodeDirs.set(k1, []);
    if (!nodeDirs.has(k2)) nodeDirs.set(k2, []);
    nodeDirs.get(k1).push({ ux, uy, pid, x: x1, y: y1 });
    nodeDirs.get(k2).push({ ux: -ux, uy: -uy, pid, x: x2, y: y2 });
  }

  function insideSameNetPad(layer, net, px, py) {
    return pads.some(p =>
      p.net === net &&
      (p.isThrough || p.layer === layer) &&
      Math.abs(px - p.x) <= p.hx + 1.0 &&
      Math.abs(py - p.y) <= p.hy + 1.0
    );
  }
  function anchoredToPadOrVia(layer, net, px, py) {
    if (insideSameNetPad(layer, net, px, py)) return true;
    return viaList.some(v => v.net === net && Math.hypot(v.x - px, v.y - py) <= v.dia / 2 + 1.0);
  }

  // 4.1 裸露拐角 <120° & 悬空死端
  for (const [key, vecs] of nodeDirs.entries()) {
    const [layerStr, net] = key.split('|');
    const layer = Number(layerStr);
    const { x, y } = vecs[0];

    if (vecs.length === 1) {
      // 检查是否落在了另一条同层同网走线中段（T 型连接）或焊盘/过孔内
      const onOtherSeg = copperLines.some(seg =>
        seg.pid !== vecs[0].pid && seg.layer === layer && seg.net === net &&
        pointToSegDist(x, y, seg.x1, seg.y1, seg.x2, seg.y2) <= 1.0
      );
      if (!onOtherSeg && !anchoredToPadOrVia(layer, net, x, y)) {
        addFinding(findings, 'warning', 'dangling_track_end', `走线 ${vecs[0].pid} (${net || '无网'}, L${layer}) 端点 @(${x.toFixed(1)}, ${y.toFixed(1)} mil) 悬空未接焊盘/过孔`);
      }
      continue;
    }

    // 焊盘内部及过孔真实圆心（<= 1.0 mil）处允许正交 90° 进出，不误报为裸露直角拐角
    const atViaCenter = viaList.some(v => v.net === net && Math.hypot(v.x - x, v.y - y) <= 1.0);
    if (insideSameNetPad(layer, net, x, y) || atViaCenter) continue;
    const uniq = [];
    for (const v of vecs) {
      if (!uniq.some(u => Math.hypot(v.ux - u.ux, v.uy - u.uy) < 0.02)) uniq.push(v);
    }
    if (uniq.length < 2) continue;
    const thresh = uniq.length === 2 ? 120.0 : 85.0;
    let minAng = 180.0;
    for (let i = 0; i < uniq.length; i++) {
      for (let j = i + 1; j < uniq.length; j++) {
        const dot = Math.max(-1, Math.min(1, uniq[i].ux * uniq[j].ux + uniq[i].uy * uniq[j].uy));
        const ang = (Math.acos(dot) * 180) / Math.PI;
        if (ang < minAng) minAng = ang;
      }
    }
    if (minAng < thresh - 0.5) {
      addFinding(findings, 'error', 'acute_or_right_angle', `L${layer} 网络 ${net || '无网'} @(${x.toFixed(1)}, ${y.toFixed(1)} mil) 存在 ${minAng.toFixed(1)}° 拐角 (< ${thresh}° 铁律)`);
    }
  }

  // 4.2 走线中段穿过非端点焊盘中心（track-over-pad）
  for (const seg of copperLines) {
    for (const pad of pads) {
      if (!pad.isThrough && pad.layer !== seg.layer) continue;
      // 跳过正常终止在该焊盘内的端点走线
      const startIn = Math.abs(seg.x1 - pad.x) <= pad.hx + 1.0 && Math.abs(seg.y1 - pad.y) <= pad.hy + 1.0;
      const endIn = Math.abs(seg.x2 - pad.x) <= pad.hx + 1.0 && Math.abs(seg.y2 - pad.y) <= pad.hy + 1.0;
      if (startIn || endIn) continue;
      if (pointToSegDist(pad.x, pad.y, seg.x1, seg.y1, seg.x2, seg.y2) < Math.min(pad.hx, pad.hy) * 0.7) {
        const sev = pad.net && seg.net && pad.net !== seg.net ? 'error' : 'warning';
        addFinding(findings, sev, 'track_over_pad', `走线 ${seg.pid} (${seg.net}, L${seg.layer}) 中段穿过非端点焊盘 ${pad.label} (${pad.net})`);
      }
    }
  }

  // 4.3 孤立铜岛（跨层经同网过孔桥接连通：整组走线/过孔未锚定任何焊盘且不在同网铺铜保护下）
  const pouredNets = new Set(pours.map(p => String(p.getState_Net?.() || '')).filter(Boolean));
  const segAdj = copperLines.map(() => []);
  const endMap = new Map();
  copperLines.forEach((seg, idx) => {
    for (const k of [`${seg.layer}|${seg.net}|${ptKey(seg.x1, seg.y1)}`, `${seg.layer}|${seg.net}|${ptKey(seg.x2, seg.y2)}`]) {
      if (!endMap.has(k)) endMap.set(k, []);
      for (const other of endMap.get(k)) {
        segAdj[idx].push(other);
        segAdj[other].push(idx);
      }
      endMap.get(k).push(idx);
    }
  });
  // 将落在同一过孔铜域内的同网跨层走线桥接连通，避免多层板内层/底层换层走线被误判为孤立铜岛
  const segTouchVia = new Uint8Array(copperLines.length);
  const viasByNet = new Map();
  for (const v of viaList) {
    if (!v.net) continue;
    if (!viasByNet.has(v.net)) viasByNet.set(v.net, []);
    viasByNet.get(v.net).push(v);
  }
  const viaToSegs = new Map();
  copperLines.forEach((seg, idx) => {
    const netVias = viasByNet.get(seg.net);
    if (!netVias) return;
    for (const v of netVias) {
      const tol = v.dia / 2 + 1.0;
      if (pointToSegDist(v.x, v.y, seg.x1, seg.y1, seg.x2, seg.y2) <= tol) {
        segTouchVia[idx] = 1;
        if (!viaToSegs.has(v.pid)) viaToSegs.set(v.pid, []);
        viaToSegs.get(v.pid).push(idx);
      }
    }
  });
  for (const idxs of viaToSegs.values()) {
    for (let i = 1; i < idxs.length; i++) {
      segAdj[idxs[0]].push(idxs[i]);
      segAdj[idxs[i]].push(idxs[0]);
    }
  }
  // 存在内电层时，含过孔且网络可能走内电层连通的线段组不误报孤立铜岛
  const hasPlaneLayer = (layers || []).some(l => String(l?.type || l?.layerType || '').toUpperCase().includes('PLANE'));
  const visited = new Uint8Array(copperLines.length);
  for (let i = 0; i < copperLines.length; i++) {
    if (visited[i]) continue;
    const queue = [i];
    visited[i] = 1;
    const group = [];
    let touchesPad = false;
    let touchesVia = false;
    while (queue.length > 0) {
      const cur = queue.pop();
      const s = copperLines[cur];
      group.push(s);
      if (segTouchVia[cur]) touchesVia = true;
      if (insideSameNetPad(s.layer, s.net, s.x1, s.y1) || insideSameNetPad(s.layer, s.net, s.x2, s.y2)) {
        touchesPad = true;
      }
      for (const nxt of segAdj[cur]) {
        if (!visited[nxt]) {
          visited[nxt] = 1;
          queue.push(nxt);
        }
      }
    }
    const planeProtected = hasPlaneLayer && touchesVia && (GND_NET_RE.test(group[0].net) || PWR_NET_RE.test(group[0].net));
    if (!touchesPad && group.length >= 2 && !pouredNets.has(group[0].net) && !planeProtected) {
      addFinding(findings, 'warning', 'floating_track_island', `孤立铜岛（网络 ${group[0].net || '无网'}，含 ${group.length} 条互连线段，未锚定任何焊盘）`, {
        pids: group.slice(0, 10).map(g => g.pid),
      });
    }
  }

  // 5. 铺铜与内电层检查：无网络死铜皮 + 内电层提示
  for (const pour of pours) {
    const net = String(pour.getState_Net?.() || '').trim();
    if (!net) {
      addFinding(findings, 'warning', 'netless_pour', `覆铜 ${pour.getState_PrimitiveId()} (L${pour.getState_Layer?.()}) 未绑定任何网络（死铜皮）`);
    }
  }
  const planeLayers = (layers || []).filter(l => String(l?.type || l?.layerType || '').toUpperCase().includes('PLANE'));
  if (planeLayers.length > 0) {
    limitations.push(
      `检测到 ${planeLayers.length} 个内电层 (PLANE)：doc reload 后内电层铺铜可能对 pcb_PrimitivePour.getAll() 不可见，且晚于内电层建立的异网过孔需以原生 pcb_Drc.check 实测反焊盘与连通性为准。`
    );
  }

  // 6. 丝印检查：放反层/反显/顶层镜像/倒置竖排/压焊盘
  const checkSilkItem = (kind, pid, text, layer, x, y, rot, fontSize, reverse, mirror, parentCompId, keyName) => {
    if (layer !== 3 && layer !== 4) return;
    const isTopSilk = layer === 3;
    if (reverse) {
      addFinding(findings, 'error', 'silkscreen_flipped', `丝印 '${text}' (${pid}, L${layer}) 开启了 reverse 反显`);
    }
    if (isTopSilk && mirror) {
      addFinding(findings, 'error', 'silkscreen_flipped', `顶层丝印 '${text}' (${pid}) 开启了 mirror 镜像（板面读反）`);
    }
    if (parentCompId && compById.has(parentCompId)) {
      const comp = compById.get(parentCompId);
      const expectSilk = comp.layer === 2 ? 4 : 3;
      if (layer !== expectSilk) {
        addFinding(findings, 'error', 'silkscreen_flipped', `器件 ${comp.des} 在 L${comp.layer}，但其丝印 '${text}' 落在对侧 L${layer}`);
      }
    }
    if (keyName === 'Designator') {
      const normRot = ((Math.round(rot) % 360) + 360) % 360;
      if (normRot === 180) {
        addFinding(findings, 'warning', 'silkscreen_upside_down', `位号 '${text}' (${pid}) 旋转 180° 倒置`);
      }
    }
    // 估算文字占位框检查是否压住同面焊盘
    const fs = Number(fontSize) > 0 ? Number(fontSize) : 40;
    const estW = Math.max(fs, String(text || '').length * fs * 0.62);
    const estH = fs;
    const sameCopperLayer = isTopSilk ? 1 : 2;
    for (const pad of pads) {
      if (!pad.isThrough && pad.layer !== sameCopperLayer) continue;
      if (Math.abs(x - pad.x) < pad.hx + estW * 0.35 && Math.abs(y - pad.y) < pad.hy + estH * 0.35) {
        addFinding(findings, 'warning', 'silk_over_pad', `丝印 '${text}' (${pid}, L${layer}) 疑似压在同面焊盘 ${pad.label} 上`);
        break;
      }
    }
  };

  for (const a of attrs) {
    const visible = Boolean(a.getState_ValueVisible?.() ?? true);
    if (!visible) continue;
    checkSilkItem(
      'attribute',
      a.getState_PrimitiveId(),
      String(a.getState_Value?.() || ''),
      Number(a.getState_Layer?.() || 0),
      Number(a.getState_X?.() || 0),
      Number(a.getState_Y?.() || 0),
      Number(a.getState_Rotation?.() || 0),
      Number(a.getState_FontSize?.() || 40),
      Boolean(a.getState_Reverse?.()),
      Boolean(a.getState_Mirror?.()),
      a.getState_ParentPrimitiveId?.(),
      String(a.getState_Key?.() || '')
    );
  }
  for (const s of strings) {
    checkSilkItem(
      'string',
      s.getState_PrimitiveId(),
      String(s.getState_Text?.() || ''),
      Number(s.getState_Layer?.() || 0),
      Number(s.getState_X?.() || 0),
      Number(s.getState_Y?.() || 0),
      Number(s.getState_Rotation?.() || 0),
      Number(s.getState_FontSize?.() || 40),
      Boolean(s.getState_Reverse?.()),
      Boolean(s.getState_Mirror?.()),
      null,
      ''
    );
  }

  // 8. 进阶走线与布局工程质检（5 条实战防复发确定性规则）
  // 8a. redundant_via_near_th：非地/非主电源过孔紧贴同网插件通孔（<= 100 mil）
  const thPads = pads.filter(p => p.isThrough && p.net && !GND_NET_RE.test(p.net));
  for (const v of viaList) {
    if (!v.net || GND_NET_RE.test(v.net)) continue;
    for (const tp of thPads) {
      if (tp.net !== v.net) continue;
      const d = Math.hypot(v.x - tp.x, v.y - tp.y);
      if (d > 2 && d <= 100) {
        addFinding(findings, 'warning', 'redundant_via_near_th', `过孔 ${v.pid} (${v.net}) 紧邻同网插件通孔 ${tp.label} 仅 ${d.toFixed(1)} mil (${(d / 39.37).toFixed(2)} mm)，插件通孔本身可换层，疑似多余过孔`, { viaId: v.pid, pad: tp.label, net: v.net });
        break;
      }
    }
  }

  // 8b. via_bypass_loop：同网走线段中段（非端点折弯）紧贴绕过过孔（圆心距 2.5 ~ 18 mil）
  for (const seg of copperLines) {
    if (!seg.net || GND_NET_RE.test(seg.net)) continue;
    const vx = seg.x2 - seg.x1, vy = seg.y2 - seg.y1, l2 = vx * vx + vy * vy;
    if (l2 < 100) continue; // 忽略 < 10 mil 短段
    for (const v of viaList) {
      if (v.net !== seg.net) continue;
      const t = ((v.x - seg.x1) * vx + (v.y - seg.y1) * vy) / l2;
      // 仅当过孔严格投影在走线段中段 (0.12 < t < 0.88) 时才判绕孔，避免误报正常的 45° 进孔前导段
      if (t <= 0.12 || t >= 0.88) continue;
      const dSeg = Math.hypot(v.x - (seg.x1 + t * vx), v.y - (seg.y1 + t * vy));
      if (dSeg >= 2.5 && dSeg <= 18) {
        addFinding(findings, 'warning', 'via_bypass_loop', `L${seg.layer} 网络 ${seg.net} 走线 ${seg.pid} 中段距同网过孔 @(${v.x.toFixed(1)}, ${v.y.toFixed(1)} mil) 仅 ${dSeg.toFixed(1)} mil，疑似绕孔小圈，应直接穿过过孔中心`, { pid: seg.pid, viaId: v.pid, net: seg.net, layer: seg.layer });
        break;
      }
    }
  }

  // 8c. mid_trace_micro_jog：全板扫描走线中段微小错位台阶（两条共线/平行 45°/水平/竖直线之间夹了 0.05~4.0 mil 微错位）或非正交微短歪段
  const midJogFlaggedPids = new Set();
  for (const seg of copperLines) {
    if (!seg.net || GND_NET_RE.test(seg.net)) continue;
    if (seg.len < 0.05 || seg.len > 4.0) continue;
    const k1 = `${seg.layer}|${seg.net}|${ptKey(seg.x1, seg.y1)}`;
    const k2 = `${seg.layer}|${seg.net}|${ptKey(seg.x2, seg.y2)}`;
    const n1 = (nodeDirs.get(k1) || []).filter(v => v.pid !== seg.pid);
    const n2 = (nodeDirs.get(k2) || []).filter(v => v.pid !== seg.pid);
    const ux = (seg.x2 - seg.x1) / seg.len;
    const uy = (seg.y2 - seg.y1) / seg.len;

    let isCollinearOffset = false;
    if (n1.length > 0 && n2.length > 0) {
      for (const a of n1) {
        for (const b of n2) {
          // 两端邻段近似平行（同方向延伸）且中间短段与它们不共线 → 直线/斜线中段错位台阶
          const parallelEnds = Math.abs(a.ux * b.ux + a.uy * b.uy) >= 0.96;
          const nonCollinearMid = Math.abs(ux * a.ux + uy * a.uy) < 0.96;
          if (parallelEnds && nonCollinearMid) {
            isCollinearOffset = true;
            break;
          }
        }
        if (isCollinearOffset) break;
      }
    }

    const ang = (((Math.atan2(seg.y2 - seg.y1, seg.x2 - seg.x1) * 180) / Math.PI) % 180 + 180) % 180;
    const mod45 = ang % 45;
    const dev45 = Math.min(mod45, 45 - mod45);
    const isSkewMicroStub = dev45 > 5.0;

    if (isCollinearOffset) {
      midJogFlaggedPids.add(seg.pid);
      addFinding(findings, 'warning', 'mid_trace_micro_jog', `L${seg.layer} 网络 ${seg.net} @(${seg.x1.toFixed(2)}, ${seg.y1.toFixed(2)} mil) 存在 ${seg.len.toFixed(2)} mil 直线/斜线中段错位台阶 (${seg.pid})，两侧走线本应拉通对齐`, { pid: seg.pid, net: seg.net, layer: seg.layer, x1: seg.x1, y1: seg.y1, x2: seg.x2, y2: seg.y2, len: Number(seg.len.toFixed(2)), kind: 'collinear_offset' });
    } else if (isSkewMicroStub) {
      // 若落在焊盘出口则留给 pad_exit_micro_jog 归类，避免重复告警
      const nearPad = pads.some(pad =>
        pad.net === seg.net && (pad.isThrough || pad.layer === seg.layer) &&
        Math.min(Math.hypot(seg.x1 - pad.x, seg.y1 - pad.y), Math.hypot(seg.x2 - pad.x, seg.y2 - pad.y)) <= Math.max(pad.hx, pad.hy) + 18
      );
      if (!nearPad) {
        midJogFlaggedPids.add(seg.pid);
        addFinding(findings, 'warning', 'mid_trace_micro_jog', `L${seg.layer} 网络 ${seg.net} @(${seg.x1.toFixed(2)}, ${seg.y1.toFixed(2)} mil) 存在 ${seg.len.toFixed(2)} mil 非正交微短歪段 (${seg.pid}, 偏离 45° 栅格 ${dev45.toFixed(1)}°)`, { pid: seg.pid, net: seg.net, layer: seg.layer, x1: seg.x1, y1: seg.y1, x2: seg.x2, y2: seg.y2, len: Number(seg.len.toFixed(2)), kind: 'skew_micro_stub' });
      }
    }
  }

  // 8d. bend_inside_pad：走线在焊盘/过孔铜皮内部折弯（专治焊盘内小勾与贴片焊盘内提前起拐）
  const bendInsidePadKeys = new Set();
  for (const [key, vecs] of nodeDirs.entries()) {
    if (vecs.length < 2) continue;
    const [layerStr, net] = key.split('|');
    if (!net || GND_NET_RE.test(net)) continue;
    const layer = Number(layerStr);
    const { x, y } = vecs[0];
    // 确认确实是非共线折弯（存在两段夹角 < 175°）
    let hasBend = false;
    for (let i = 0; i < vecs.length && !hasBend; i++) {
      for (let j = i + 1; j < vecs.length; j++) {
        const dot = Math.max(-1, Math.min(1, vecs[i].ux * vecs[j].ux + vecs[i].uy * vecs[j].uy));
        const ang = (Math.acos(dot) * 180) / Math.PI;
        if (ang < 175.0) { hasBend = true; break; }
      }
    }
    if (!hasBend) continue;
    // 检查该折弯点是否落在同网焊盘铜皮内部（且偏离真实圆心 > 0.5 mil）
    let matched = false;
    for (const pad of pads) {
      if (pad.net !== net) continue;
      if (!pad.isThrough && pad.layer !== layer) continue;
      const distCenter = Math.hypot(x - pad.x, y - pad.y);
      if (distCenter <= 0.5) continue;
      const inside = pad.isThrough
        ? distCenter < Math.min(pad.hx, pad.hy) - 0.5
        : (Math.abs(x - pad.x) < pad.hx - 0.5 && Math.abs(y - pad.y) < pad.hy - 0.5);
      if (inside) {
        bendInsidePadKeys.add(key);
        addFinding(findings, 'warning', 'bend_inside_pad', `L${layer} 焊盘 ${pad.label} (${net}) 铜皮内部 @(${x.toFixed(1)}, ${y.toFixed(1)} mil) 存在折弯拐点（偏离圆心 ${distCenter.toFixed(2)} mil），应从圆心直出至焊盘外再拐弯`, { pad: pad.label, net, layer, x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), offsetMil: Number(distCenter.toFixed(2)) });
        matched = true;
        break;
      }
    }
    if (matched) continue;
    // 也检查过孔铜皮内部偏心折弯
    for (const v of viaList) {
      if (v.net !== net) continue;
      const distCenter = Math.hypot(x - v.x, y - v.y);
      if (distCenter > 0.5 && distCenter < v.dia / 2 - 0.5) {
        bendInsidePadKeys.add(key);
        addFinding(findings, 'warning', 'bend_inside_pad', `L${layer} 过孔 ${v.pid} (${net}) 铜环内部 @(${x.toFixed(1)}, ${y.toFixed(1)} mil) 存在偏心折弯（偏离圆心 ${distCenter.toFixed(2)} mil），应从过孔圆心直出`, { viaId: v.pid, net, layer, x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), offsetMil: Number(distCenter.toFixed(2)) });
        break;
      }
    }
  }

  // 8e. off_center_pad_entry：走线端点落在通孔焊盘/过孔铜皮内却偏离真实圆心（> 0.5 mil）
  const offCenterChecked = new Set();
  for (const [key, vecs] of nodeDirs.entries()) {
    if (vecs.length !== 1 || bendInsidePadKeys.has(key)) continue;
    const [layerStr, net] = key.split('|');
    if (!net || GND_NET_RE.test(net)) continue;
    const layer = Number(layerStr);
    const { x, y, pid } = vecs[0];
    for (const pad of pads) {
      if (!pad.isThrough || pad.net !== net) continue;
      const distCenter = Math.hypot(x - pad.x, y - pad.y);
      if (distCenter > 0.5 && distCenter < Math.min(pad.hx, pad.hy) - 0.5) {
        const dedup = `${layer}|${pad.label}|${pid}`;
        if (!offCenterChecked.has(dedup)) {
          offCenterChecked.add(dedup);
          addFinding(findings, 'warning', 'off_center_pad_entry', `L${layer} 走线 ${pid} (${net}) 偏心接入通孔焊盘 ${pad.label}，端点偏离圆心 ${distCenter.toFixed(2)} mil`, { pid, pad: pad.label, net, layer, x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), offsetMil: Number(distCenter.toFixed(2)) });
        }
        break;
      }
    }
    for (const v of viaList) {
      if (v.net !== net) continue;
      const distCenter = Math.hypot(x - v.x, y - v.y);
      if (distCenter > 0.5 && distCenter < v.dia / 2 - 0.5) {
        const dedup = `${layer}|${v.pid}|${pid}`;
        if (!offCenterChecked.has(dedup)) {
          offCenterChecked.add(dedup);
          addFinding(findings, 'warning', 'off_center_pad_entry', `L${layer} 走线 ${pid} (${net}) 偏心接入过孔 ${v.pid}，端点偏离圆心 ${distCenter.toFixed(2)} mil`, { pid, viaId: v.pid, net, layer, x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), offsetMil: Number(distCenter.toFixed(2)) });
        }
        break;
      }
    }
  }

  // 8f. short_via_hop：非电源/非地信号网短距连续换层（两颗同网过孔经同层纯走线直连且无焊盘，中心距 <= 260 mil）
  const segByLayerNet = new Map();
  copperLines.forEach((seg, idx) => {
    if (!seg.net || GND_NET_RE.test(seg.net) || PWR_NET_RE.test(seg.net)) return;
    const k = `${seg.layer}|${seg.net}`;
    if (!segByLayerNet.has(k)) segByLayerNet.set(k, []);
    segByLayerNet.get(k).push(idx);
  });
  const reportedViaPairs = new Set();
  for (const [k, idxs] of segByLayerNet.entries()) {
    const [layerStr, net] = k.split('|');
    const layer = Number(layerStr);
    const netVias = viasByNet.get(net) || [];
    if (netVias.length < 2) continue;
    // 在单层内做连通分量划分（仅同层端点相连）
    const localEnd = new Map();
    const localAdj = new Map();
    for (const idx of idxs) {
      localAdj.set(idx, []);
      const s = copperLines[idx];
      for (const pk of [ptKey(s.x1, s.y1), ptKey(s.x2, s.y2)]) {
        if (!localEnd.has(pk)) localEnd.set(pk, []);
        for (const o of localEnd.get(pk)) {
          localAdj.get(idx).push(o);
          localAdj.get(o).push(idx);
        }
        localEnd.get(pk).push(idx);
      }
    }
    const localVis = new Set();
    for (const startIdx of idxs) {
      if (localVis.has(startIdx)) continue;
      const q = [startIdx];
      localVis.add(startIdx);
      const compSegs = [];
      let touchesAnyPad = false;
      const touchedVias = new Map();
      while (q.length > 0) {
        const cur = q.pop();
        const s = copperLines[cur];
        compSegs.push(s);
        if (insideSameNetPad(layer, net, s.x1, s.y1) || insideSameNetPad(layer, net, s.x2, s.y2)) {
          touchesAnyPad = true;
        }
        for (const v of netVias) {
          if (pointToSegDist(v.x, v.y, s.x1, s.y1, s.x2, s.y2) <= v.dia / 2 + 1.0) {
            touchedVias.set(v.pid, v);
          }
        }
        for (const nxt of (localAdj.get(cur) || [])) {
          if (!localVis.has(nxt)) { localVis.add(nxt); q.push(nxt); }
        }
      }
      if (!touchesAnyPad && touchedVias.size >= 2) {
        const vArr = Array.from(touchedVias.values());
        for (let i = 0; i < vArr.length; i++) {
          for (let j = i + 1; j < vArr.length; j++) {
            const d = Math.hypot(vArr[i].x - vArr[j].x, vArr[i].y - vArr[j].y);
            if (d <= 260) {
              const pairKey = [vArr[i].pid, vArr[j].pid].sort().join('|');
              if (!reportedViaPairs.has(pairKey)) {
                reportedViaPairs.add(pairKey);
                addFinding(findings, 'warning', 'short_via_hop', `L${layer} 信号网 ${net} 在 @(${vArr[i].x.toFixed(1)}, ${vArr[i].y.toFixed(1)}) 与 @(${vArr[j].x.toFixed(1)}, ${vArr[j].y.toFixed(1)} mil) 之间仅相距 ${d.toFixed(1)} mil (${(d / 39.37).toFixed(2)} mm) 连续打双过孔换层（无焊盘分支），请核查能否合并或单层直通`, { net, layer, via1: vArr[i].pid, via2: vArr[j].pid, distMil: Number(d.toFixed(1)), segCount: compSegs.length });
              }
            }
          }
        }
      }
    }
  }

  // 8g. pad_exit_micro_jog：贴片/通孔焊盘出口短折微步（0.05 ~ 8 mil，排除已由 bend_inside_pad/off_center_pad_entry 精准捕获的项）
  for (const seg of copperLines) {
    if (!seg.net || GND_NET_RE.test(seg.net)) continue;
    if (midJogFlaggedPids.has(seg.pid)) continue;
    const k1 = `${seg.layer}|${seg.net}|${ptKey(seg.x1, seg.y1)}`;
    const k2 = `${seg.layer}|${seg.net}|${ptKey(seg.x2, seg.y2)}`;
    if (bendInsidePadKeys.has(k1) || bendInsidePadKeys.has(k2)) continue;
    const segLen = seg.len;
    if (segLen < 0.05 || segLen > 8.0) continue;
    for (const pad of pads) {
      if (pad.net !== seg.net) continue;
      if (!pad.isThrough && pad.layer !== seg.layer) continue;
      const d1 = Math.hypot(seg.x1 - pad.x, seg.y1 - pad.y);
      const d2 = Math.hypot(seg.x2 - pad.x, seg.y2 - pad.y);
      if (Math.min(d1, d2) <= Math.max(pad.hx, pad.hy) + 18) {
        addFinding(findings, 'warning', 'pad_exit_micro_jog', `L${seg.layer} 焊盘 ${pad.label} (${seg.net}) 出口存在 ${segLen.toFixed(2)} mil 短折微步 (${seg.pid})，建议按焊盘真实中心直出消除扭腰`, { pid: seg.pid, pad: pad.label, net: seg.net, layer: seg.layer, x1: seg.x1, y1: seg.y1, x2: seg.x2, y2: seg.y2, len: Number(segLen.toFixed(2)) });
        break;
      }
    }
  }

  // 8d. mixed_bus_widths：同一总线组（如 ADC_D0~D15、EXT_IO0~9）混用多种线宽（忽略 <= 25 mil 短颈段）
  const busWidths = new Map();
  for (const seg of copperLines) {
    if (!seg.net || GND_NET_RE.test(seg.net) || PWR_NET_RE.test(seg.net)) continue;
    if (Math.hypot(seg.x2 - seg.x1, seg.y2 - seg.y1) <= 25) continue;
    const m = seg.net.match(/^([A-Za-z_]+)\d+([A-Za-z0-9_]*)$/);
    if (!m) continue;
    const busKey = `${m[1]}*${m[2]}`;
    if (!busWidths.has(busKey)) busWidths.set(busKey, { nets: new Set(), widths: new Set() });
    const entry = busWidths.get(busKey);
    entry.nets.add(seg.net);
    const wVal = Number(seg.w ?? seg.width ?? seg.lineWidth ?? 0);
    if (wVal > 0) entry.widths.add(Number(wVal.toFixed(1)));
  }
  for (const [busKey, entry] of busWidths.entries()) {
    if (entry.nets.size >= 3 && entry.widths.size > 1) {
      const ws = Array.from(entry.widths).sort((a, b) => a - b).join(' / ');
      addFinding(findings, 'warning', 'mixed_bus_widths', `总线组 '${busKey}' (${entry.nets.size} 条网) 混用多种线宽 (${ws} mil)，同类普通信号建议统一线宽`, { bus: busKey, widths: ws });
    }
  }

  // 8h. 去耦电容 PCB 布局与同层直连核查（三阶段闭环的阶段 2 & 阶段 3）
  const icPwrPads = pads.filter(p => /^U\d+$/i.test(p.des) && !p.isThrough && p.net && PWR_NET_RE.test(p.net) && !GND_NET_RE.test(p.net));
  const capPadsByDes = new Map();
  for (const p of pads) {
    if (!/^C\d+$/i.test(p.des)) continue;
    if (!capPadsByDes.has(p.des)) capPadsByDes.set(p.des, []);
    capPadsByDes.get(p.des).push(p);
  }
  function sameLayerDirectConnected(net, layer, pA, pB) {
    const segs = copperLines.filter(s => s.net === net && s.layer === layer);
    if (segs.length === 0) return false;
    const n = segs.length;
    const vis = new Uint8Array(n);
    const q = [];
    for (let i = 0; i < n; i++) {
      if (pointToSegDist(pA.x, pA.y, segs[i].x1, segs[i].y1, segs[i].x2, segs[i].y2) <= 22) { vis[i] = 1; q.push(i); }
    }
    while (q.length > 0) {
      const cur = q.pop();
      const s = segs[cur];
      if (pointToSegDist(pB.x, pB.y, s.x1, s.y1, s.x2, s.y2) <= 22) return true;
      for (let j = 0; j < n; j++) {
        if (vis[j]) continue;
        const o = segs[j];
        if (
          Math.hypot(s.x1 - o.x1, s.y1 - o.y1) <= 2 || Math.hypot(s.x1 - o.x2, s.y1 - o.y2) <= 2 ||
          Math.hypot(s.x2 - o.x1, s.y2 - o.y1) <= 2 || Math.hypot(s.x2 - o.x2, s.y2 - o.y2) <= 2
        ) { vis[j] = 1; q.push(j); }
      }
    }
    return false;
  }
  for (const [capDes, cpads] of capPadsByDes.entries()) {
    if (cpads.length !== 2) continue;
    const pwrPad = cpads.find(p => p.net && PWR_NET_RE.test(p.net) && !GND_NET_RE.test(p.net));
    const gndPad = cpads.find(p => p.net && GND_NET_RE.test(p.net));
    if (!pwrPad || !gndPad) continue;
    const cands = icPwrPads
      .filter(ip => ip.net === pwrPad.net)
      .map(ip => ({ ip, distMm: Math.hypot(ip.x - pwrPad.x, ip.y - pwrPad.y) / 39.37007874 }))
      .sort((a, b) => a.distMm - b.distMm);
    if (cands.length === 0) continue;
    const best = cands[0];
    if (best.distMm > 4.0) {
      addFinding(findings, 'warning', 'decoupling_far_from_ic', `去耦电容 ${capDes} (${pwrPad.net}) 距最近同网 IC 电源脚 ${best.ip.label} 达 ${best.distMm.toFixed(2)} mm (> 4.0 mm)，疑似放错位置或远离归属引脚`, { cap: capDes, net: pwrPad.net, nearestIcPin: best.ip.label, distMm: Number(best.distMm.toFixed(2)) });
    }
    const direct = best.ip.layer === pwrPad.layer && sameLayerDirectConnected(pwrPad.net, pwrPad.layer, pwrPad, best.ip);
    if (!direct) {
      addFinding(findings, 'warning', 'decoupling_no_direct_trace', `去耦电容 ${capDes} (${pwrPad.net}, L${pwrPad.layer}) 与最近 IC 电源脚 ${best.ip.label} (L${best.ip.layer}, 距 ${best.distMm.toFixed(2)} mm) 无同层铜箔直连（疑似各打过孔走内层导致高频去耦失效）`, { cap: capDes, net: pwrPad.net, nearestIcPin: best.ip.label, distMm: Number(best.distMm.toFixed(2)), layer: pwrPad.layer });
    }
  }

  // 8e. mounting_hole_grid：定位孔（MH*）正交中心距核对 10.0 mm (1 cm) 整数倍
  const allStandalonePads = (await safeCall(() => eda.pcb_PrimitivePad.getAll(), [], limitations, 'pcb_PrimitivePad.getAll')) || [];
  const mhPads = allStandalonePads
    .filter(p => /^MH\d*$/i.test(String(p.getState_PadNumber?.() || '')))
    .map(p => ({ num: String(p.getState_PadNumber()), x: Number(p.getState_X()), y: Number(p.getState_Y()) }));
  for (let i = 0; i < mhPads.length; i++) {
    for (let j = i + 1; j < mhPads.length; j++) {
      const dx = Math.abs(mhPads[i].x - mhPads[j].x);
      const dy = Math.abs(mhPads[i].y - mhPads[j].y);
      if (dx < 8 || dy < 8) {
        const distMm = Math.hypot(dx, dy) / 39.37007874;
        const rem = Math.abs(distMm - Math.round(distMm / 10) * 10);
        if (rem > 0.25) {
          addFinding(findings, 'info', 'mounting_hole_grid', `定位孔 ${mhPads[i].num} 与 ${mhPads[j].num} 中心距为 ${distMm.toFixed(2)} mm，非实验室 10.0 mm (1 cm) 整倍距，请确认是否受结构限制豁免`, { mh1: mhPads[i].num, mh2: mhPads[j].num, distMm: Number(distMm.toFixed(2)) });
        }
      }
    }
  }

  return buildResult('pcb', docInfo, {
    components: comps.length,
    pads: pads.length,
    copperLines: copperLines.length,
    vias: viaList.length,
    pours: pours.length,
    totalGndSmd,
    farGndSmd,
  }, findings, limitations);
}

function buildResult(mode, docInfo, stats, findings, limitations) {
  const counts = { error: 0, warning: 0, info: 0 };
  const byRule = {};
  const groupedSummary = {};
  for (const f of findings) {
    counts[f.severity] = (counts[f.severity] || 0) + 1;
    byRule[f.rule] = (byRule[f.rule] || 0) + 1;
    // 按器件或网络聚合高频告警，防止 50+ 条散落坐标淹没系统性根因
    const m = f.meta || {};
    let groupKey = null;
    if (m.pad && typeof m.pad === 'string') {
      groupKey = m.pad.split('.')[0];
    } else if (m.net && typeof m.net === 'string') {
      groupKey = m.net;
    }
    if (groupKey && ['bend_inside_pad', 'off_center_pad_entry', 'short_via_hop', 'pad_exit_micro_jog', 'mid_trace_micro_jog', 'decoupling_far_from_ic', 'decoupling_no_direct_trace', 'decap_far'].includes(f.rule)) {
      if (!groupedSummary[f.rule]) groupedSummary[f.rule] = {};
      groupedSummary[f.rule][groupKey] = (groupedSummary[f.rule][groupKey] || 0) + 1;
    }
  }
  return {
    mode,
    documentUuid: docInfo?.uuid || null,
    documentType: docInfo?.documentType || null,
    passed: counts.error === 0,
    strictPassed: counts.error === 0 && counts.warning === 0,
    counts,
    byRule,
    groupedSummary,
    stats,
    limitations,
    findings: findings.slice(0, 80),
    truncatedFindings: Math.max(0, findings.length - 80),
  };
}

const docInfo = await eda.dmt_SelectControl.getCurrentDocumentInfo();
if (!docInfo) {
  throw new Error('未能读取当前激活文档信息，请确认嘉立创 EDA 桌面端已打开原理图或 PCB 标签页');
}

// 官方文档枚举：1 = 原理图页，3 = PCB 文档
if (docInfo.documentType === 1) {
  return await lintSchematic(docInfo);
}
if (docInfo.documentType === 3) {
  return await lintPcb(docInfo);
}
throw new Error(`当前激活文档类型 (${docInfo.documentType}) 不支持静态质检，请先切换到原理图页或 PCB 标签页后再运行`);
