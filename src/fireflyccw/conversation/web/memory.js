"use strict";

window.FireflyMemory = (() => {
  window.FlyI18n = window.FlyI18n || {t: (text, params) => String(text).replace(
    /\{([A-Za-z_]\w*)\}/g, (match, key) => params && key in params ? params[key] : match)};
  const t = window.FlyI18n.t;
  const $ = id => document.getElementById(id);
  const typeNames = {core_profile: "核心画像", relationship: "互动约定", entity: "实体", event: "经历", commitment: "待办", state: "短期状态"}; // i18n: keep (catalog key; translated at use site)
  let memory, chat, graph = {nodes: [], edges: [], stats: {}, conflicts: []}, selected = null;
  const nodeById = new Map();
  let chatOpen = false, animation = 0, lastFrame = 0, stableFrames = 0, scale = 1, pan = {x: 0, y: 0};
  let drag = null, hovered = null, pointer = {x: 0, y: 0}, recallIds = new Set(), recallEdges = new Set();
  let writingState = null, writingOpen = false, writingTab = "charter", writingRequest = 0;
  let canvasMetrics = {left: 0, top: 0, width: 0, height: 0, ratio: 1};
  let themeCache = null, repulsionVisits = 0;
  const EXACT_REPULSION_LIMIT = 160, REPULSION_CELL_SIZE = 96;

  const json = raw => { try { return JSON.parse(raw); } catch { return {ok: false, error: t("无法读取记忆数据。")}; } };
  function status(kind, message, error = false) {
    const target = $(`${kind}-memory-status`);
    target.textContent = message; target.dataset.error = String(error);
  }
  const call = (name, args, done) => {
    const finish = result => {
      const kind = name.startsWith("writing") ? "writing" : "chat";
      if (!result.ok) { status(kind, result.error || t("操作失败。"), true); return; }
      if (!["chatGraph", "chatNodeSources", "chatPreviewRecall", "writingState"].includes(name)) status(kind, result.message || t("操作成功。"));
      done(result);
    };
    if (!memory || typeof memory[name] !== "function") return finish({ok: false, error: t("记忆桥接不可用。")});
    memory[name](...(args || []), raw => finish(json(raw)));
  };
  const formData = form => {
    const data = {};
    new FormData(form).forEach((value, key) => {
      const field = form.elements[key];
      if (field?.type === "checkbox") data[key] = field.checked;
      else if (field?.type === "number") data[key] = value === "" ? null : Number(value);
      else data[key] = String(value);
    });
    form.querySelectorAll('input[type="checkbox"]').forEach(field => data[field.name] = field.checked);
    return data;
  };
  const lines = value => String(value || "").split(/\r?\n/).map(item => item.trim()).filter(Boolean);
  const csv = value => String(value || "").split(/[,，]/).map(item => item.trim()).filter(Boolean);
  function node(tag, text = "", className = "") {
    const value = document.createElement(tag);
    value.textContent = text;
    if (className) value.className = className;
    return value;
  }
  function button(text, action, className = "secondary-button") {
    const value = node("button", text, className);
    value.type = "button"; value.onclick = action;
    return value;
  }

  const categoryOrder = Object.keys(typeNames);
  const labelBoxes = [], focusIds = new Set(), focusEdges = new Set();
  let hoveredEdge = null, lastFilterType = "";

  function fitCanvas() {
    const canvas = $("chat-memory-canvas"), box = canvas?.parentElement;
    if (!canvas || !box) return;
    const boxRect = box.getBoundingClientRect(), rect = canvas.getBoundingClientRect();
    const ratio = Math.min(1.75, window.devicePixelRatio || 1);
    const width = Math.max(1, Math.floor(boxRect.width * ratio)), height = Math.max(1, Math.floor(boxRect.height * ratio));
    canvasMetrics = {
      left: rect.left, top: rect.top,
      width: Math.max(1, rect.width),
      height: Math.max(1, rect.height),
      ratio,
    };
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
  }
  function calculateDegrees() {
    for (const item of graph.nodes || []) item.degree = 0;
    for (const edge of graph.edges || []) {
      const source = nodeById.get(edge.source_id), target = nodeById.get(edge.target_id);
      if (source) source.degree++;
      if (target && target !== source) target.degree++;
    }
  }
  function layoutNodes() {
    const canvas = $("chat-memory-canvas");
    if (!canvas) return;
    const nodes = graph.nodes || [], width = canvasMetrics.width || Math.max(1, canvas.clientWidth), height = canvasMetrics.height || Math.max(1, canvas.clientHeight);
    const cx = width / 2, cy = (height - 16) / 2, baseRadius = Math.min(width, height) * .16;
    let initialized = false;
    const groups = Object.create(null);
    nodes.forEach(item => { (groups[item.node_type] ||= []).push(item); });
    categoryOrder.forEach((type, categoryIndex) => {
      const group = groups[type] || [];
      group.sort((a, b) => (b.degree || 0) - (a.degree || 0) || String(a.id).localeCompare(String(b.id)));
      const sector = categoryIndex * (Math.PI * 2 / categoryOrder.length) - Math.PI / 2;
      group.forEach((item, index) => {
        if (item.x != null && item.y != null) return;
        const ring = Math.floor(index / 3), slot = index % 3, angle = sector + (slot - 1) * .28 + ring * .43;
        const radius = baseRadius + ring * Math.min(width, height) * .10 + Math.max(0, 2 - Math.min(2, item.degree || 0)) * 8;
        item.clusterAngle = sector;
        item.x = cx + Math.cos(angle) * radius;
        item.y = cy + Math.sin(angle) * radius;
        item.vx = 0; item.vy = 0;
        initialized = true;
      });
    });
    for (const item of nodes) {
      if (item.x != null && item.y != null) continue;
      const angle = (Number(item.id) || 0) * 2.39996;
      item.clusterAngle = angle; item.x = cx + Math.cos(angle) * baseRadius; item.y = cy + Math.sin(angle) * baseRadius;
      item.vx = 0; item.vy = 0;
      initialized = true;
    }
    if (initialized && width >= 40 && height >= 40) { for (let i = 0; i < 45; i++) tick(); fitView(); }
  }
  function nodeRadius(item) { return 5.5 + 5.5 * Math.max(.1, Math.min(1, Number(item.strength) || .5)) + Math.min(2.5, (item.degree || 0) * .35); }
  function repelPair(nodes, radii, first, second) {
    const a = nodes[first], b = nodes[second], dx = a.x - b.x, dy = a.y - b.y, distance = Math.max(1, Math.hypot(dx, dy));
    const ux = dx / distance, uy = dy / distance, repel = 720 / Math.max(360, distance * distance);
    let fx = ux * repel, fy = uy * repel;
    const minimum = radii[first] + radii[second] + 18, overlap = minimum - distance;
    if (overlap > 0) { const collision = overlap * .028; fx += ux * collision; fy += uy * collision; }
    a.fx += fx; a.fy += fy; b.fx -= fx; b.fy -= fy;
    repulsionVisits++;
  }
  function applyRepulsion(nodes, radii) {
    if (nodes.length <= EXACT_REPULSION_LIMIT) {
      for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) repelPair(nodes, radii, i, j);
      return;
    }
    const buckets = Object.create(null), cells = [];
    const keyOf = (x, y) => `${x},${y}`;
    nodes.forEach((item, index) => {
      const x = Math.floor(item.x / REPULSION_CELL_SIZE), y = Math.floor(item.y / REPULSION_CELL_SIZE);
      const key = keyOf(x, y);
      let bucket = buckets[key];
      if (!bucket) { bucket = buckets[key] = {x, y, order: cells.length, indices: []}; cells.push(bucket); }
      bucket.indices.push(index);
    });
    for (const bucket of cells) {
      for (let offsetX = -1; offsetX <= 1; offsetX++) for (let offsetY = -1; offsetY <= 1; offsetY++) {
        const neighbor = buckets[keyOf(bucket.x + offsetX, bucket.y + offsetY)];
        if (!neighbor || neighbor.order < bucket.order) continue;
        if (neighbor === bucket) {
          for (let i = 0; i < bucket.indices.length; i++) {
            for (let j = i + 1; j < bucket.indices.length; j++) repelPair(nodes, radii, bucket.indices[i], bucket.indices[j]);
          }
        } else {
          for (const first of bucket.indices) for (const second of neighbor.indices) repelPair(nodes, radii, first, second);
        }
      }
    }
  }
  function tick() {
    const nodes = graph.nodes || [], edges = graph.edges || [];
    if (!nodes.length) return 0;
    repulsionVisits = 0;
    const width = canvasMetrics.width, height = canvasMetrics.height;
    if (width < 40 || height < 40) return 0;
    const cx = width / 2, cy = (height - 16) / 2, limit = Math.min(width, height) * .43;
    let maxDegree = 1;
    for (const item of nodes) maxDegree = Math.max(maxDegree, item.degree || 0);
    for (const a of nodes) {
      const dx = cx - a.x, dy = cy - a.y, distance = Math.max(1, Math.hypot(dx, dy));
      const hub = Math.min(1, (a.degree || 0) / maxDegree), targetRadius = Math.min(width, height) * (.13 + (1 - hub) * .20);
      const radial = (distance - targetRadius) * .0042;
      const angle = a.clusterAngle ?? -Math.PI / 2, sectorRadius = targetRadius * .82;
      const sx = cx + Math.cos(angle) * sectorRadius - a.x, sy = cy + Math.sin(angle) * sectorRadius - a.y;
      a.fx = dx / distance * radial + sx * .0014 + (a.pinned ? dx * .0014 : 0);
      a.fy = dy / distance * radial + sy * .0014 + (a.pinned ? dy * .0014 : 0);
      if (distance > limit) { const soft = (distance - limit) * .006; a.fx += dx / distance * soft; a.fy += dy / distance * soft; }
    }
    applyRepulsion(nodes, nodes.map(nodeRadius));
    for (const edge of edges) {
      const a = nodeById.get(edge.source_id), b = nodeById.get(edge.target_id);
      if (!a || !b || a === b) continue;
      const dx = b.x - a.x, dy = b.y - a.y, distance = Math.max(1, Math.hypot(dx, dy));
      const ideal = 108 - Math.max(0, Math.min(1, Number(edge.weight) || .5)) * 24;
      const pull = (distance - ideal) * .008 * (.65 + (Number(edge.weight) || .5) * .35);
      const fx = dx / distance * pull, fy = dy / distance * pull;
      a.fx += fx; a.fy += fy; b.fx -= fx; b.fy -= fy;
    }
    let maxDelta = 0;
    for (const a of nodes) {
      if (drag?.node === a) continue;
      const x = a.x, y = a.y;
      a.vx = Math.max(-7, Math.min(7, (a.vx + a.fx) * .82));
      a.vy = Math.max(-7, Math.min(7, (a.vy + a.fy) * .82));
      a.x += a.vx; a.y += a.vy;
      maxDelta = Math.max(maxDelta, Math.hypot(a.x - x, a.y - y));
    }
    return maxDelta;
  }
  function roundedRect(ctx, x, y, width, height, radius) {
    if (ctx.roundRect) { ctx.roundRect(x, y, width, height, radius); return; }
    ctx.moveTo(x + radius, y); ctx.lineTo(x + width - radius, y); ctx.arc(x + width - radius, y + radius, radius, -Math.PI / 2, 0);
    ctx.lineTo(x + width, y + height - radius); ctx.arc(x + width - radius, y + height - radius, radius, 0, Math.PI / 2);
    ctx.lineTo(x + radius, y + height); ctx.arc(x + radius, y + height - radius, radius, Math.PI / 2, Math.PI);
    ctx.lineTo(x, y + radius); ctx.arc(x + radius, y + radius, radius, Math.PI, Math.PI * 1.5); ctx.closePath();
  }
  function curvePoint(source, target, edge) {
    const dx = target.x - source.x, dy = target.y - source.y, distance = Math.max(1, Math.hypot(dx, dy));
    const bend = ((((Number(edge.id) || 0) * 17 + Number(source.id) * 7 + Number(target.id) * 11) % 13) - 6) * .9;
    return {x: (source.x + target.x) / 2 - dy / distance * bend, y: (source.y + target.y) / 2 + dx / distance * bend};
  }
  function addFocus() {
    focusIds.clear(); focusEdges.clear();
    const anchorIds = new Set();
    if (selected) anchorIds.add(selected.id);
    if (hovered) anchorIds.add(hovered.id);
    if (hoveredEdge) { anchorIds.add(hoveredEdge.source_id); anchorIds.add(hoveredEdge.target_id); }
    if (!anchorIds.size) return;
    for (const edge of graph.edges || []) {
      if (!anchorIds.has(edge.source_id) && !anchorIds.has(edge.target_id)) continue;
      focusEdges.add(edge.id); focusIds.add(edge.source_id); focusIds.add(edge.target_id);
    }
    anchorIds.forEach(id => focusIds.add(id));
  }
  function labelText(item, full) {
    const label = String(item.label || t("节点"));
    if (full || Array.from(label).length <= 8) return label;
    return `${Array.from(label).slice(0, 7).join("")}…`;
  }
  function drawLabel(ctx, item, text, x, y, ink, labelBg, labelLine) {
    const fontSize = Math.max(9.5, Math.min(12, 11.5 / Math.max(0.62, scale)));
    const height = Math.round(fontSize * 1.72), radius = Math.min(8, height / 2);
    ctx.font = `${fontSize}px Segoe UI, Microsoft YaHei, sans-serif`;
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const width = Math.max(28, (ctx.measureText?.(text).width || text.length * fontSize) + 20);
    const candidates = [{x, y}, {x: item.x, y: item.y - nodeRadius(item) - 19}, {x: item.x + nodeRadius(item) + width / 2 + 8, y: item.y + 4}];
    let chosen = null;
    for (const candidate of candidates) {
      const left = candidate.x * scale + pan.x - width * scale / 2, top = candidate.y * scale + pan.y - height * scale / 2;
      const candidateBox = {left, top, right: left + width * scale, bottom: top + height * scale};
      if (!labelBoxes.some(other => candidateBox.left < other.right && candidateBox.right > other.left && candidateBox.top < other.bottom && candidateBox.bottom > other.top)) { chosen = {candidate, box: candidateBox}; break; }
    }
    if (!chosen) return false;
    labelBoxes.push(chosen.box);
    const {candidate} = chosen;
    ctx.save(); ctx.globalAlpha = 1; ctx.fillStyle = labelBg; ctx.strokeStyle = labelLine; ctx.lineWidth = .8;
    ctx.beginPath(); roundedRect(ctx, candidate.x - width / 2, candidate.y - height / 2, width, height, radius); ctx.fill(); ctx.stroke();
    ctx.fillStyle = ink; ctx.fillText(text, candidate.x, candidate.y); ctx.restore();
    return true;
  }
  function draw() {
    const canvas = $("chat-memory-canvas"); if (!canvas || !canvasMetrics.width || !canvasMetrics.height) return;
    const ctx = canvas.getContext("2d"), ratio = canvasMetrics.ratio, theme = getTheme();
    const {colors, ink, line, nebulaColor, chatAccent, gold, labelBg, labelLine, accentRing, highlightTop, nodeDeep, lineStrong, muted, light} = theme;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0); ctx.clearRect(0, 0, canvasMetrics.width, canvasMetrics.height);
    const width = canvasMetrics.width, height = canvasMetrics.height;
    const nebula = ctx.createRadialGradient(width / 2, height * .42, 0, width / 2, height * .42, Math.max(width, height) * .72);
    nebula.addColorStop(0, nebulaColor); nebula.addColorStop(1, "transparent");
    ctx.fillStyle = nebula; ctx.globalAlpha = 1; ctx.fillRect?.(0, 0, width, height);
    ctx.fillStyle = line;
    for (let x = 14; x < width; x += 24) for (let y = 14; y < height; y += 24) { ctx.beginPath(); ctx.arc(x, y, .55, 0, Math.PI * 2); ctx.fill(); }
    addFocus(); const strongFocus = Boolean(selected || hovered || hoveredEdge), pathHighlight = !strongFocus && recallIds.size > 0;
    labelBoxes.length = 0;
    for (const item of graph.nodes || []) {
      const radius = nodeRadius(item) + 4;
      labelBoxes.push({left: (item.x - radius) * scale + pan.x, top: (item.y - radius) * scale + pan.y, right: (item.x + radius) * scale + pan.x, bottom: (item.y + radius) * scale + pan.y});
    }
    ctx.save(); ctx.translate(pan.x, pan.y); ctx.scale(scale, scale);
    for (const edge of graph.edges || []) {
      const source = nodeById.get(edge.source_id), target = nodeById.get(edge.target_id); if (!source || !target || source === target) continue;
      const focused = focusEdges.has(edge.id) || edge.id === hoveredEdge?.id, direct = (selected && (edge.source_id === selected.id || edge.target_id === selected.id)) || (hovered && (edge.source_id === hovered.id || edge.target_id === hovered.id)) || edge.id === hoveredEdge?.id, active = strongFocus ? focused : recallEdges.has(edge.id), dim = strongFocus ? (focused ? 1 : .1) : 1, control = curvePoint(source, target, edge);
      const gradient = ctx.createLinearGradient(source.x, source.y, target.x, target.y);
      gradient.addColorStop(0, colors[source.node_type] || chatAccent); gradient.addColorStop(1, colors[target.node_type] || chatAccent);
      ctx.globalAlpha = strongFocus ? (focused ? 1 : .1) : (active ? 1 : .56); ctx.strokeStyle = gradient; ctx.lineWidth = active ? 2.5 + (edge.weight || .5) : .65 + (edge.weight || .5) * 1.1;
      ctx.beginPath(); ctx.moveTo(source.x, source.y); ctx.quadraticCurveTo(control.x, control.y, target.x, target.y); ctx.stroke();
      if (active) {
        ctx.globalAlpha = dim * .35; ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(source.x, source.y); ctx.quadraticCurveTo(control.x, control.y, target.x, target.y); ctx.stroke();
        const pulse = (Date.now() / 900 + (Number(edge.id) || 0) * .13) % 1, px = (1 - pulse) * ((1 - pulse) * source.x + pulse * control.x) + pulse * ((1 - pulse) * control.x + pulse * target.x), py = (1 - pulse) * ((1 - pulse) * source.y + pulse * control.y) + pulse * ((1 - pulse) * control.y + pulse * target.y);
        ctx.globalAlpha = dim; ctx.fillStyle = gold; ctx.beginPath(); ctx.arc(px, py, 2.5, 0, Math.PI * 2); ctx.fill();
        if (direct) {
          const angle = Math.atan2(target.y - control.y, target.x - control.x), tipX = target.x - Math.cos(angle) * (nodeRadius(target) + 3), tipY = target.y - Math.sin(angle) * (nodeRadius(target) + 3), baseX = tipX - Math.cos(angle) * 8, baseY = tipY - Math.sin(angle) * 8;
          ctx.beginPath(); ctx.moveTo(tipX, tipY); ctx.lineTo(baseX - Math.cos(angle - Math.PI / 2) * 4, baseY - Math.sin(angle - Math.PI / 2) * 4); ctx.lineTo(baseX - Math.cos(angle + Math.PI / 2) * 4, baseY - Math.sin(angle + Math.PI / 2) * 4); ctx.closePath(); ctx.fill();
          const relation = String(edge.relation || t("关联")), relationText = edge.id === hoveredEdge?.id || Array.from(relation).length <= 8 ? relation : `${Array.from(relation).slice(0, 7).join("")}…`;
          ctx.font = "10px Segoe UI, Microsoft YaHei, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillStyle = ink; ctx.globalAlpha = dim * .9;
          const labelX = control.x, labelY = control.y - 5, relationWidth = (ctx.measureText?.(relationText).width || relationText.length * 9) + 12, relationBox = {left: (labelX - relationWidth / 2) * scale + pan.x, top: (labelY - 9) * scale + pan.y, right: (labelX + relationWidth / 2) * scale + pan.x, bottom: (labelY + 9) * scale + pan.y};
          if (!labelBoxes.some(box => relationBox.left < box.right && relationBox.right > box.left && relationBox.top < box.bottom && relationBox.bottom > box.top)) {
            labelBoxes.push(relationBox);
            ctx.beginPath(); roundedRect(ctx, labelX - relationWidth / 2, labelY - 9, relationWidth, 18, 8); ctx.fillStyle = labelBg;
            ctx.fill();
            ctx.fillStyle = ink; ctx.fillText(edge.relation === relationText ? edge.relation : relationText, labelX, labelY);
          }
        }
      }
    }
    const nodes = graph.nodes || [];
    for (const item of nodes) {
      const radius = nodeRadius(item), color = colors[item.node_type] || colors.state, active = item.id === selected?.id, over = item.id === hovered?.id;
      const recalled = !strongFocus && recallIds.has(item.id);
      const nodeAlpha = (strongFocus && !focusIds.has(item.id) ? .15 : pathHighlight && !recalled ? .45 : 1) * (item.status === "dormant" ? .48 : 1);
      const haloRadius = radius * (active || over || recallIds.has(item.id) ? 2.4 : 1.85), haloAlpha = light ? (active || over ? .22 : .11) : (active || over ? .38 : .22);
      const halo = ctx.createRadialGradient(item.x, item.y, radius * .25, item.x, item.y, haloRadius); halo.addColorStop(0, color); halo.addColorStop(.45, color); halo.addColorStop(1, "transparent");
      ctx.globalAlpha = nodeAlpha * haloAlpha;
      ctx.fillStyle = halo; ctx.beginPath(); ctx.arc(item.x, item.y, haloRadius, 0, Math.PI * 2); ctx.fill();
      if (recalled || active || over) { ctx.globalAlpha = nodeAlpha; ctx.beginPath(); ctx.strokeStyle = accentRing; ctx.lineWidth = active || over ? 2 : 1.3; ctx.arc(item.x, item.y, radius + (active || over ? 9 : 5), 0, Math.PI * 2); ctx.stroke(); }
      const body = ctx.createRadialGradient(item.x - radius * .35, item.y - radius * .45, radius * .15, item.x, item.y, radius);
      body.addColorStop(0, light ? "rgba(255, 255, 255, 0.68)" : highlightTop); body.addColorStop(.35, color); body.addColorStop(1, nodeDeep);
      ctx.globalAlpha = nodeAlpha;
      ctx.fillStyle = body; ctx.beginPath(); ctx.arc(item.x, item.y, radius, 0, Math.PI * 2); ctx.fill(); ctx.globalAlpha = 1;
      ctx.globalAlpha = nodeAlpha; ctx.strokeStyle = active || over ? ink : lineStrong; ctx.lineWidth = active ? 2.4 : 1; ctx.stroke();
      ctx.fillStyle = light ? "rgba(255, 255, 255, 0.85)" : "rgba(255, 255, 255, 0.72)"; ctx.beginPath(); ctx.arc(item.x - radius * .3, item.y - radius * .35, Math.max(1.2, radius * .18), 0, Math.PI * 2); ctx.fill();
      if (item.pinned) { ctx.setLineDash?.([3, 3]); ctx.strokeStyle = gold; ctx.lineWidth = 1.4; ctx.beginPath(); ctx.arc(item.x, item.y, radius + 5, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash?.([]); }
      if (item.status === "dormant") { ctx.setLineDash?.([2, 3]); ctx.strokeStyle = muted; ctx.beginPath(); ctx.arc(item.x, item.y, radius + 2, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash?.([]); }
    }
    const labelNodes = nodes.slice().sort((a, b) => {
      const score = item => item.id === selected?.id ? 1000 : item.id === hovered?.id ? 900 : focusIds.has(item.id) ? 800 : recallIds.has(item.id) ? 700 : item.pinned ? 600 : 100 + (item.degree || 0) * 4 + (Number(item.strength) || 0) * 10;
      return score(b) - score(a);
    });
    let shownLabels = 0;
    for (const item of labelNodes) {
      if (!strongFocus && shownLabels >= 14) break;
      if (strongFocus && !focusIds.has(item.id)) continue;
      const important = strongFocus || item.id === selected?.id || item.id === hovered?.id;
      if (drawLabel(ctx, item, labelText(item, important), item.x, item.y + nodeRadius(item) + 17, ink, labelBg, labelLine)) shownLabels++;
    }
    ctx.restore();
    const zoom = $("chat-memory-zoom-level"); if (zoom) zoom.textContent = `${Math.round(scale * 100)}%`;
  }
  function frame(time) {
    if (!chatOpen) { animation = 0; return; }
    if (time - lastFrame > 24) {
      const maxDelta = tick(); stableFrames = !drag && maxDelta < .08 ? stableFrames + 1 : 0;
      draw(); lastFrame = time;
      if (stableFrames >= 12) { animation = 0; return; }
    }
    animation = requestAnimationFrame(frame);
  }
  function wakeCanvas() {
    stableFrames = 0;
    if (chatOpen && !animation) { lastFrame = 0; animation = requestAnimationFrame(frame); }
  }
  function fitView() {
    const canvas = $("chat-memory-canvas"), nodes = graph.nodes || [];
    if (!canvas || !nodes.length || canvas.clientWidth < 40 || canvas.clientHeight < 40) return;
    let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
    nodes.forEach(item => { const radius = nodeRadius(item) + 24; left = Math.min(left, item.x - radius); right = Math.max(right, item.x + radius); top = Math.min(top, item.y - radius); bottom = Math.max(bottom, item.y + radius); });
    const margin = Math.min(canvas.clientWidth, canvas.clientHeight) * .14, usableHeight = Math.max(1, canvas.clientHeight - 36), boxWidth = Math.max(1, right - left), boxHeight = Math.max(1, bottom - top);
    scale = Math.max(.45, Math.min(1.8, Math.min((canvas.clientWidth - margin * 2) / boxWidth, (usableHeight - margin * 2) / boxHeight)));
    pan = {x: canvas.clientWidth / 2 - (left + right) / 2 * scale, y: usableHeight / 2 - (top + bottom) / 2 * scale};
    draw(); wakeCanvas();
  }
  function focusNode(item) {
    if (!item) return;
    const canvas = $("chat-memory-canvas"); selected = item; pan = {x: canvas.clientWidth / 2 - item.x * scale, y: canvas.clientHeight / 2 - item.y * scale};
    renderInspector(); draw(); wakeCanvas();
  }
  function startCanvas() { fitCanvas(); layoutNodes(); wakeCanvas(); }
  function stopCanvas() { if (animation) cancelAnimationFrame(animation); animation = 0; }
  function renderStats() {
    const stats = $("chat-memory-stats"); if (!stats) return;
    const by = graph.stats?.by_status || {};
    stats.replaceChildren(
      node("span", t("神经元 {count}", {count: graph.stats?.nodes || 0}), "memory-stat"),
      node("span", t("突触 {count}", {count: graph.stats?.edges || 0}), "memory-stat"),
      node("span", t("置顶 {count}", {count: graph.nodes.filter(item => item.pinned).length}), "memory-stat"),
      node("span", t("休眠 {count}", {count: by.dormant || 0}), "memory-stat"),
      node("span", t("冲突 {count}", {count: graph.conflicts?.length || by.conflict || 0}), "memory-stat"),
    );
  }
  function renderLegend() {
    const target = $("chat-memory-legend"); if (!target) return; target.replaceChildren();
    Object.entries(typeNames).forEach(([key, label]) => {
      const item = node("button", t(label), `memory-legend-item memory-legend-${key}`); item.type = "button";
      item.setAttribute("aria-pressed", String($("chat-memory-type")?.value === key));
      item.onclick = () => { const select = $("chat-memory-type"); select.value = select.value === key ? "" : key; select.onchange(); };
      target.append(item);
    });
  }
  function applyActivePaths() {
    if ($("chat-memory-query").value.trim()) return;
    const trace = $("chat-memory-paths")?.checked ? graph.last_trace : null;
    recallIds = new Set([...(trace?.seed_ids || []), ...(trace?.activated_nodes || []).map(item => item.id)]);
    recallEdges = new Set(trace?.traversed_edges || []);
  }
  function refreshGraph() {
    if (!memory) return;
    call("chatGraph", [Boolean($("chat-memory-dormant")?.checked)], result => {
      if (!result.ok) return;
      graph = result.graph || {nodes: [], edges: [], stats: {}};
      graph.nodes.forEach(item => {
        const old = nodeById.get(item.id);
        if (old) { item.x = old.x; item.y = old.y; item.vx = old.vx; item.vy = old.vy; }
      });
      const type = $("chat-memory-type")?.value;
      if (type) graph.nodes = graph.nodes.filter(item => item.node_type === type);
      nodeById.clear();
      graph.nodes.forEach(item => nodeById.set(item.id, item));
      calculateDegrees();
      if (selected) selected = nodeById.get(selected.id) || null;
      if (hovered) hovered = nodeById.get(hovered.id) || null;
      if (drag?.node) {
        drag.node = nodeById.get(drag.node.id);
        if (!drag.node) { drag = null; $("chat-memory-canvas").parentElement.classList.remove("dragging"); }
      }
      $("chat-memory-empty").hidden = graph.nodes.length > 0;
      applyActivePaths(); renderStats(); renderLegend(); layoutNodes();
      if (lastFilterType !== type) { lastFilterType = type || ""; fitView(); } else draw();
      wakeCanvas(); renderInspector();
    });
  }
  function getTheme() {
    const root = document.documentElement, key = root.dataset.theme || "";
    if (themeCache?.key === key) return themeCache;
    const style = getComputedStyle(root), colorOf = name => style.getPropertyValue(name).trim();
    themeCache = {
      key, light: key === "light",
      colors: Object.fromEntries(Object.keys(typeNames).map(type => [type, colorOf(`--memory-${type}`)])),
      ink: colorOf("--ink"), line: colorOf("--line"), nebulaColor: colorOf("--memory-nebula"),
      chatAccent: colorOf("--chat-accent"), gold: colorOf("--gold"), labelBg: colorOf("--memory-label-bg"),
      labelLine: colorOf("--memory-label-line"), accentRing: colorOf("--chat-accent-ring"),
      highlightTop: colorOf("--highlight-top"), nodeDeep: colorOf("--memory-node-deep"),
      lineStrong: colorOf("--line-strong"), muted: colorOf("--muted"),
    };
    return themeCache;
  }
  function nodeAt(x, y) {
    const localX = (x - pan.x) / scale, localY = (y - pan.y) / scale, nodes = graph.nodes || [];
    for (let index = nodes.length - 1; index >= 0; index--) {
      const item = nodes[index];
      if (Math.hypot(item.x - localX, item.y - localY) <= nodeRadius(item) + 6) return item;
    }
    return null;
  }
  function renderInspector() {
    const empty = $("chat-memory-inspector-empty"), content = $("chat-memory-inspector-content");
    if (!selected) { empty.hidden = false; content.hidden = true; return; }
    empty.hidden = true; content.hidden = false;
    content.classList.remove?.("inspector-enter"); void content.offsetWidth; content.classList.add?.("inspector-enter");
    $("chat-memory-node-label").textContent = selected.label;
    $("chat-memory-node-summary").textContent = `${t(typeNames[selected.node_type] || selected.node_type)} · ${selected.summary || t("暂无摘要")}`;
    $("chat-memory-node-status").textContent = selected.status === "dormant" ? t("休眠") : selected.status === "conflict" ? t("待确认冲突") : selected.pinned ? t("置顶") : t("活跃");
    $("chat-memory-strength").value = selected.strength || 0; $("chat-memory-activation").value = selected.activation || 0;
    $("chat-memory-pin").textContent = selected.pinned ? t("取消置顶") : t("置顶");
    $("chat-memory-wake").hidden = selected.status !== "dormant";
    const edges = $("chat-memory-edges"); edges.replaceChildren();
    for (const edge of graph.edges.filter(item => item.source_id === selected.id || item.target_id === selected.id)) {
      const other = nodeById.get(edge.source_id === selected.id ? edge.target_id : edge.source_id);
      const row = node("div", "", "memory-list-item");
      const target = node("button", `${edge.relation} · ${other?.label || t("节点")} · ${Number(edge.weight).toFixed(2)}`, "memory-edge-target text-button"); target.type = "button";
      target.onclick = () => focusNode(other); row.onmouseenter = () => { hoveredEdge = edge; hovered = other; draw(); }; row.onmouseleave = () => { hoveredEdge = null; if (hovered === other) hovered = null; draw(); };
      row.append(target, button(t("断开"), () => call("chatDeleteEdge", [edge.id], refreshGraph), "text-button")); edges.append(row);
    }
    call("chatNodeSources", [selected.id], result => {
      const sourceBox = $("chat-memory-sources"); sourceBox.replaceChildren();
      (result.sources || []).forEach(source => sourceBox.append(node("div", `${source.quote_excerpt || t("无摘录")} · ${source.created_at || ""}`, "memory-list-item")));
      if (!sourceBox.children.length) sourceBox.append(node("p", t("暂无原始对话出处。"), "memory-empty"));
    });
  }
  function refreshRecall() {
    const query = $("chat-memory-query").value.trim(); if (!query) { applyActivePaths(); draw(); return; }
    call("chatPreviewRecall", [query], result => {
      if (!result.ok) return;
      if ($("chat-memory-query").value.trim() !== query) return;
      const preview = result.preview || result, trace = preview.trace || {};
      recallIds = new Set((preview.nodes || []).map(item => item.id).concat(preview.pinned?.map(item => item.id) || []));
      recallEdges = new Set(trace.traversed_edges || []);
      graph.nodes.forEach(item => { const hit = (preview.nodes || []).find(nodeValue => nodeValue.id === item.id); if (hit) item.score = hit.score; });
      draw();
    });
  }
  function openNodeForm(item = null) {
    const form = $("chat-memory-node-form"); form.hidden = false;
    form.elements.id.value = item?.id || ""; form.elements.node_type.value = item?.node_type || "event";
    form.elements.label.value = item?.label || ""; form.elements.summary.value = item?.summary || "";
    form.elements.aliases.value = item?.aliases?.join(", ") || ""; form.elements.strength.value = item?.strength ?? .5; form.elements.pinned.checked = Boolean(item?.pinned);
  }
  function openEdgeForm() {
    const form = $("chat-memory-edge-form"); form.hidden = false;
    ["source_id", "target_id"].forEach(name => { const select = form.elements[name]; select.replaceChildren(); graph.nodes.forEach(item => select.append(new Option(item.label, item.id))); });
  }
  function setCharterEditing(editing) {
    $("writing-charter-form").hidden = !editing;
    $("writing-charter-edit-toggle").textContent = editing ? t("收起编辑") : t("手动编辑");
    $("writing-charter-edit-toggle").setAttribute("aria-expanded", String(editing));
  }
  function renderCharterSummary(charter) {
    const target = $("writing-charter-summary"); target.replaceChildren();
    const fields = [
      ["core_thesis", "核心论题"], ["doc_type", "文稿类型"], ["scope_in", "纳入范围"], // i18n: keep (catalog keys; translated when rendered)
      ["scope_out", "排除范围（禁止跑偏）"], ["audience_tone", "读者与语气"], ["locked_rules", "硬约束规则"], // i18n: keep (catalog keys; translated when rendered)
    ];
    for (const [key, label] of fields) {
      const value = charter[key];
      const items = (Array.isArray(value) ? value : [value]).filter(item => String(item || "").trim());
      if (!items.length) continue;
      const row = node("div", "", "memory-charter-row");
      row.append(node("dt", t(label)));
      const content = node("dd", "", Array.isArray(value) ? "memory-charter-chips" : "");
      if (Array.isArray(value)) items.forEach(item => content.append(node("span", item, "memory-charter-chip")));
      else content.textContent = value;
      row.append(content); target.append(row);
    }
    if (!target.children.length) target.append(node("p", t("正常对话、定提纲或改稿时会自动沉淀，无需手动填写；已有旧对话可点击「从历史自动提炼」。"), "memory-charter-empty"));
    else {
      const list = node("dl"); list.append(...target.children); target.replaceChildren(list);
    }
  }
  function renderWriting() {
    const result = writingState || {}, state = result.state;
    const openGaps = (state?.open_gaps || []).filter(item => item.status === "open");
    $("writing-memory-project").textContent = result.project_name || t("尚未选择项目");
    const count = (state?.alerts || []).filter(item => ["open", "acknowledged"].includes(item.status)).length + openGaps.length;
    $("writing-memory-badge").textContent = count ? String(count) : "";
    $("writing-memory-badge").hidden = !count;
    window.FireflyWritingPane?.sync();
    ["writing-charter-lock-toggle", "writing-charter-edit-toggle", "writing-memory-backfill"].forEach(id => $(id).disabled = !state);
    if (!state) {
      ["writing-charter-summary", "writing-charter-history", "writing-sections", "writing-gaps",
        "writing-terms", "writing-facts", "writing-claims", "writing-decisions", "writing-alerts"].forEach(id => $(id).replaceChildren());
      $("writing-charter-form").reset();
      setCharterEditing(false);
      $("writing-charter-lock-toggle").textContent = t("锁定方向锚");
      $("writing-charter-lock").textContent = t("请先新建或选择一个写作项目。");
      status("writing", t("请先新建或选择一个写作项目。"));
      return;
    }
    const charter = state.charter || {}, form = $("writing-charter-form");
    renderCharterSummary(charter);
    if (form.hidden) {
      ["core_thesis", "doc_type", "audience_tone"].forEach(key => form.elements[key].value = charter[key] || "");
      ["scope_in", "scope_out", "locked_rules"].forEach(key => form.elements[key].value = (charter[key] || []).join("\n"));
    }
    $("writing-charter-lock").textContent = charter.locked ? t("方向锚已锁定，用户仍可显式修改。") : t("方向锚未锁定。");
    $("writing-charter-lock-toggle").textContent = charter.locked ? t("解锁方向锚") : t("锁定方向锚");
    const history = $("writing-charter-history"); history.replaceChildren(); (result.history || []).slice().reverse().forEach(item => history.append(node("div", `${item.actor} · ${item.reason || t("更新")} · ${item.created_at}`, "memory-card")));
    renderCards("writing-sections", state.sections, item => `${item.section_key} · ${item.title || t("未命名")} · ${item.status}${item.needs_verify ? t(" · 待复核") : ""}`, [
      item => t("必写点：{points}", {points: (item.required_points || []).join("、") || t("暂无")}),
      item => t("已写摘要：{summary}", {summary: item.written_summary || t("暂无")}),
      item => t("文档：{path}", {path: item.doc_path || t("尚未关联")}),
    ]);
    const gaps = $("writing-gaps"); gaps.replaceChildren(); openGaps.forEach(item => { const card = node("div", "", "memory-card"); card.append(node("strong", `[${item.gap_type}] ${item.description}`), button(t("已补齐"), () => call("writingResolveGap", [item.id], refreshWriting), "text-button")); gaps.append(card); });
    renderCards("writing-terms", state.glossary, item => `${item.canonical_term}${item.locked ? t(" · 已锁定") : ""}`, [item => item.definition]);
    renderCards("writing-facts", state.locked_facts, item => `${item.fact_key} = ${item.value_text}${item.needs_verify ? t(" · 待复核") : ""}`, [item => item.unit_or_scope]);
    renderCards("writing-claims", state.claims, item => item.claim_text, [item => `${item.epistemic_type} · ${item.qualifiers || t("无限定")}`]);
    renderCards("writing-decisions", state.decisions, item => item.summary, [item => `${item.rationale || t("无理由")}${item.forbidden_regression ? t(" · 禁止回退：{regression}", {regression: item.forbidden_regression}) : ""}`]);
    const alerts = $("writing-alerts"); alerts.replaceChildren(); (state.alerts || []).filter(item => item.status !== "resolved").forEach(item => { const card = node("div", "", `memory-card memory-alert-${item.severity}`); card.append(node("strong", `${item.severity} · ${item.category}`), node("p", item.message)); const actions = node("div", "", "memory-card-actions"); actions.append(button(t("知晓"), () => call("writingResolveAlert", [item.id, "acknowledged"], refreshWriting), "text-button"), button(t("解决"), () => call("writingResolveAlert", [item.id, "resolved"], refreshWriting), "text-button")); card.append(actions); alerts.append(card); });
  }
  function renderCards(id, items, title, descriptions) {
    const target = $(id); if (!target) return; target.replaceChildren();
    (items || []).forEach(item => { const card = node("div", "", `memory-card${item.needs_verify ? " memory-card-review" : ""}`); card.append(node("strong", title(item))); descriptions.forEach(fn => card.append(node("p", fn(item)))); target.append(card); });
    if (!target.children.length) target.append(node("p", t("暂无登记。"), "memory-empty"));
  }
  function refreshWriting() {
    const request = ++writingRequest;
    call("writingState", [], result => {
      if (request !== writingRequest) return;
      if (writingState?.project_id !== result.project_id) {
        setCharterEditing(false);
        status("writing", "");
      }
      writingState = result; renderWriting();
    });
  }
  function setWritingOpen(open) {
    writingOpen = Boolean(open && chat?.mode === "writing");
    $("writing-memory-panel").hidden = !writingOpen;
    $("writing-memory-toggle").classList.toggle("active", writingOpen);
    $("writing-memory-toggle").setAttribute("aria-expanded", String(writingOpen));
    if (writingOpen) {
      window.FireflyWritingPane?.setLastTab("memory");
      window.workspaceUI?.setOpen(false, true);
      window.FireflyReading?.setReadingOpen(false);
      window.FireflyNovel?.setNovelOpen(false);
      refreshWriting();
    }
    window.FireflyWritingPane?.sync();
  }
  function zoomAt(x, y, factor) {
    const previous = scale, next = Math.max(.45, Math.min(2.6, previous * factor));
    if (next === previous) return;
    pan.x = x - (x - pan.x) * next / previous; pan.y = y - (y - pan.y) * next / previous; scale = next; draw(); wakeCanvas();
  }
  let pendingZoomFit = false, memoryZoomed = false;
  function setMemoryZoom(zoomed, refit = true) {
    memoryZoomed = Boolean(zoomed);
    document.body.classList?.toggle?.("memory-zoom", memoryZoomed);
    const zoomBtn = $("chat-memory-zoom");
    if (zoomBtn) zoomBtn.textContent = memoryZoomed ? t("还原尺寸") : t("放大查看");
    const expandBtn = $("chat-memory-expand");
    if (expandBtn) {
      expandBtn.setAttribute("aria-pressed", String(memoryZoomed));
      expandBtn.title = memoryZoomed ? t("退出全屏放大 (Esc)") : t("全屏放大画布");
      expandBtn.setAttribute("aria-label", memoryZoomed ? t("退出全屏放大") : t("全屏放大画布"));
    }
    const expandLabel = $("chat-memory-expand-label");
    if (expandLabel) expandLabel.textContent = memoryZoomed ? t("退出放大") : t("放大画布");
    if (refit) { pendingZoomFit = true; startCanvas(); fitView(); }
  }
  function bindForms() {
    $("chat-memory-query").onkeydown = event => { if (event.key === "Enter") refreshRecall(); };
    $("chat-memory-query").oninput = () => { applyActivePaths(); draw(); };
    $("chat-memory-paths").onchange = () => { applyActivePaths(); draw(); };
    $("chat-memory-recall").onclick = refreshRecall; $("chat-memory-dormant").onchange = refreshGraph; $("chat-memory-type").onchange = refreshGraph;
    $("chat-memory-new-node").onclick = () => openNodeForm(); $("chat-memory-new-edge").onclick = openEdgeForm; $("chat-memory-decay").onclick = () => call("chatRunDecay", [], refreshGraph);
    $("chat-memory-backfill").onclick = () => call("chatBackfill", [], () => {});
    $("chat-memory-reset").onclick = () => { scale = 1; pan = {x: 0, y: 0}; draw(); wakeCanvas(); };
    $("chat-memory-zoom").onclick = () => setMemoryZoom(!memoryZoomed);
    if ($("chat-memory-expand")) $("chat-memory-expand").onclick = () => setMemoryZoom(!memoryZoomed);
    $("chat-memory-fit").onclick = fitView; $("chat-memory-zoom-in").onclick = () => zoomAt($("chat-memory-canvas").clientWidth / 2, $("chat-memory-canvas").clientHeight / 2, 1.15); $("chat-memory-zoom-out").onclick = () => zoomAt($("chat-memory-canvas").clientWidth / 2, $("chat-memory-canvas").clientHeight / 2, .87);
    $("chat-memory-node-cancel").onclick = () => $("chat-memory-node-form").hidden = true; $("chat-memory-edge-cancel").onclick = () => $("chat-memory-edge-form").hidden = true;
    $("chat-memory-node-form").onsubmit = event => { event.preventDefault(); const data = formData(event.target); data.aliases = csv(data.aliases); if (data.id) data.id = Number(data.id); else delete data.id; call("chatSaveNode", [JSON.stringify(data)], result => { if (result.ok) { event.target.reset(); event.target.hidden = true; refreshGraph(); } }); };
    $("chat-memory-edge-form").onsubmit = event => { event.preventDefault(); const data = formData(event.target); call("chatSaveEdge", [Number(data.source_id), Number(data.target_id), data.relation, Number(data.weight)], result => { if (result.ok) { event.target.reset(); event.target.hidden = true; refreshGraph(); } }); };
    $("chat-memory-edit").onclick = () => selected && openNodeForm(selected);
    $("chat-memory-pin").onclick = () => selected && call("chatTogglePin", [selected.id, !selected.pinned], refreshGraph); $("chat-memory-wake").onclick = () => selected && call("chatWakeNode", [selected.id], refreshGraph); $("chat-memory-delete").onclick = () => selected && call("chatDeleteNode", [selected.id, true], refreshGraph);
    const canvas = $("chat-memory-canvas");
    canvas.onpointerdown = event => { pointer = {x: event.clientX - canvasMetrics.left, y: event.clientY - canvasMetrics.top}; const hit = nodeAt(pointer.x, pointer.y); drag = hit ? {node: hit, x: pointer.x, y: pointer.y} : {pan: true, x: pointer.x, y: pointer.y}; canvas.setPointerCapture(event.pointerId); canvas.parentElement.classList.add("dragging"); wakeCanvas(); };
    canvas.onpointermove = event => { const x = event.clientX - canvasMetrics.left, y = event.clientY - canvasMetrics.top; pointer = {x, y}; if (!drag) { hovered = nodeAt(x, y); canvas.classList.toggle("hovering", Boolean(hovered)); wakeCanvas(); return; } if (drag.node) { drag.node.x = (x - pan.x) / scale; drag.node.y = (y - pan.y) / scale; drag.node.vx = drag.node.vy = 0; } else { pan.x += x - drag.x; pan.y += y - drag.y; drag.x = x; drag.y = y; } wakeCanvas(); };
    canvas.onpointerleave = () => { if (!drag) { hovered = null; canvas.classList.remove("hovering"); wakeCanvas(); } };
     canvas.onpointerup = event => { const click = drag && Math.hypot(pointer.x - drag.x, pointer.y - drag.y) < 4; if (drag?.node && click) { selected = drag.node; renderInspector(); } else if (drag && !drag.node && click) { const hadSelected = Boolean(selected); selected = null; hovered = null; if (hadSelected) renderInspector(); } drag = null; canvas.releasePointerCapture(event.pointerId); canvas.parentElement.classList.remove("dragging"); draw(); wakeCanvas(); };
    canvas.onpointercancel = event => { drag = null; canvas.releasePointerCapture(event.pointerId); canvas.parentElement.classList.remove("dragging"); wakeCanvas(); };
    canvas.ondblclick = event => { if (!nodeAt(event.offsetX, event.offsetY)) fitView(); };
    canvas.onwheel = event => { event.preventDefault(); zoomAt(event.clientX - canvasMetrics.left, event.clientY - canvasMetrics.top, event.deltaY < 0 ? 1.1 : .9); };
    $("writing-memory-toggle").onclick = () => setWritingOpen(!writingOpen); $("writing-memory-close").onclick = () => setWritingOpen(false); $("writing-memory-refresh").onclick = refreshWriting;
    document.querySelectorAll("[data-memory-tab]").forEach(tab => tab.onclick = () => { writingTab = tab.dataset.memoryTab; document.querySelectorAll("[data-memory-tab]").forEach(item => item.setAttribute("aria-selected", String(item === tab))); document.querySelectorAll("[data-memory-panel]").forEach(panel => { const active = panel.dataset.memoryPanel === writingTab; panel.hidden = !active; if (active) { panel.classList.remove?.("memory-panel-enter"); void panel.offsetWidth; panel.classList.add?.("memory-panel-enter"); } }); });
    $("writing-charter-edit-toggle").onclick = () => {
      if (!writingState?.state) return;
      const editing = $("writing-charter-form").hidden;
      setCharterEditing(false); renderWriting(); setCharterEditing(editing);
    };
    $("writing-charter-cancel").onclick = () => { setCharterEditing(false); renderWriting(); };
    $("writing-memory-backfill").onclick = () => call("writingBackfill", [], () => {});
    $("writing-charter-form").onsubmit = event => { event.preventDefault(); const data = formData(event.target); ["scope_in", "scope_out", "locked_rules"].forEach(key => data[key] = lines(data[key])); data.locked = writingState?.state?.charter?.locked || false; call("writingUpdateCharter", [JSON.stringify(data)], () => { setCharterEditing(false); refreshWriting(); }); };
    $("writing-charter-lock-toggle").onclick = () => {
      const charter = writingState?.state?.charter;
      if (charter) call("writingUpdateCharter", [JSON.stringify({locked: !charter.locked, reason: t("用户切换方向锚锁定状态")})], refreshWriting);
    };
    const simple = (id, method, transform = value => value) => $(id).onsubmit = event => { event.preventDefault(); call(method, [JSON.stringify(transform(formData(event.target)))], () => { event.target.reset(); const drawer = event.target.closest?.("details.memory-add-drawer"); if (drawer) drawer.open = false; refreshWriting(); }); };
    simple("writing-section-form", "writingUpsertSection", data => { data.order_index = Number(data.order_index || 0); data.required_points = lines(data.required_points); data.planned_evidence = []; return data; });
    simple("writing-gap-form", "writingAddGap"); simple("writing-term-form", "writingUpsertTerm", data => { data.aliases_forbidden = csv(data.aliases_forbidden); return data; }); simple("writing-fact-form", "writingUpsertFact"); simple("writing-claim-form", "writingAddClaim"); simple("writing-decision-form", "writingAddDecision");
    $("writing-audit-form").onsubmit = event => {
      event.preventDefault();
      const data = formData(event.target);
      call("writingAuditText", [data.text || "", data.section_key || ""], result => {
        event.target.reset(); refreshWriting();
        status("writing", t("巡检完成，命中 {count} 条告警。", {count: (result.result || []).length}));
      });
    };
  }
  function context(value) {
    const changed = chat?.mode !== value?.mode || chat?.active_project !== value?.active_project;
    chat = value;
    if (changed) {
      writingRequest++; writingState = null; renderWriting();
    }
    $("writing-memory-toggle").hidden = value?.mode !== "writing";
    if (value?.mode !== "writing") setWritingOpen(false);
    else if (changed || writingOpen) refreshWriting();
    window.FireflyWritingPane?.setMode(value?.mode);
    window.FireflyWritingPane?.sync();
  }
  function init(memoryBridge, chatBridge) {
    memory = memoryBridge; chat = chatBridge?.state || chat;
    if (window.MutationObserver) {
      new window.MutationObserver(() => { themeCache = null; if (chatOpen) draw(); }).observe(document.documentElement, {
        attributes: true, attributeFilter: ["data-theme"],
      });
    }
    bindForms(); window.addEventListener("resize", () => { startCanvas(); draw(); });
    window.addEventListener("keydown", event => {
      if (event.key === "Escape" && chatOpen && memoryZoomed) {
        event.preventDefault(); event.stopPropagation(); setMemoryZoom(false);
      }
    }, true);
    const box = $("chat-memory-canvas")?.parentElement;
    if (window.ResizeObserver && box) {
      let {width, height} = box.getBoundingClientRect();
      const observer = new window.ResizeObserver(() => {
        const rect = box.getBoundingClientRect();
        if (rect.width === width && rect.height === height) return;
        width = rect.width; height = rect.height;
        if (chatOpen) {
          startCanvas();
          if (pendingZoomFit) { pendingZoomFit = false; fitView(); } else draw();
        }
      });
      observer.observe(box);
    }
    memory?.changed?.connect(kind => { if (kind === "chat" || kind === "context") { if (chatOpen) refreshGraph(); } if (kind === "writing" || kind === "context") { if (chat?.mode === "writing") refreshWriting(); } });
    memory?.statusMessage?.connect((kind, message) => { if (message) status(kind, message); });
  }
  function openChat() { chatOpen = true; refreshGraph(); startCanvas(); }
  function closeChat() { chatOpen = false; pendingZoomFit = false; if (memoryZoomed) setMemoryZoom(false, false); drag = null; $("chat-memory-canvas").parentElement.classList.remove("dragging"); stopCanvas(); }
  return {init, context, openChat, closeChat, refreshGraph, refreshWriting, setWritingOpen};
})();
