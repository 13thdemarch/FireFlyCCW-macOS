"use strict";

window.FireflyCode = (() => {
  window.FlyI18n = window.FlyI18n || {t: (text, params) => String(text).replace(
    /\{([A-Za-z_]\w*)\}/g, (match, key) => params && key in params ? params[key] : match)};
  const t = window.FlyI18n.t;
  const isProjectMode = mode => mode === "writing" || mode === "code";
  const copy = {
    get brand() { return t("编程工作台"); },
    get heading() { return t("代码仓库"); },
    get greeting() { return t("开始一个编程任务"); },
    get subtitle() { return t("打开本地代码库，浏览结构、修改源码并在审视区核对差异。"); },
    get placeholder() { return t("描述需求、粘贴报错或指定要查看的文件…"); },
    get newProject() { return t("新建项目"); },
    get openProject() { return t("打开代码库"); },
  };
  const permissionLabels = {request_review: "审批模式", turbo: "Turbo"}; // i18n: keep (catalog key; translated at use site)
  const statusLabels = {
    pending_approval: "审批中", running: "运行中", completed: "成功", // i18n: keep (catalog keys; translated at use site)
    failed: "失败", denied: "已拒绝", cancelled: "已中止", stopped: "已停止", timeout: "超时", // i18n: keep (catalog keys; translated at use site)
  }; // i18n: keep (catalog keys; translated at use site)
  const riskLabels = {low: "低风险", medium: "中风险", high: "高风险"}; // i18n: keep (catalog keys; translated at use site)
  const codeModes = {
    implement: "开发", // i18n: keep (catalog keys; translated at use site)
    plan: "规划 · 只读", // i18n: keep (catalog keys; translated at use site)
    debug: "排错", // i18n: keep (catalog keys; translated at use site)
    review: "审查 · 只读", // i18n: keep (catalog keys; translated at use site)
  }; // i18n: keep (catalog keys; translated at use site)
  const contextIcons = {file: "▤", folder: "□", git_diff: "⑂", terminal: "›_"};
  const memoryKinds = {guardrail: "红线", command: "命令", convention: "约定", pitfall: "排错"}; // i18n: keep (catalog keys; translated at use site)
  let bridge = null, state = null, pendingApproval = null, terminalLogs = [];
  const conversationTitles = new Map();
  let memory = null, memoryState = null, memoryFilter = "all";
  let approvalLocked = false, stopRequested = false, bound = false, permissionOpen = false;
  let contextOpen = false, contextTimer = 0, contextQuery = "";

  const $ = id => document.getElementById(id);
  const text = (tag, value = "", className = "") => {
    const node = document.createElement(tag);
    node.textContent = value;
    if (className) node.className = className;
    return node;
  };
  const svg = paths => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    node.setAttribute("viewBox", "0 0 24 24");
    node.setAttribute("aria-hidden", "true");
    for (const d of paths) {
      const path = document.createElementNS(node.namespaceURI, "path");
      path.setAttribute("d", d);
      node.append(path);
    }
    return node;
  };
  const parse = raw => {
    try {
      const value = window.FireflyBridgeUtils?.parseBridgeJson
        ? window.FireflyBridgeUtils.parseBridgeJson(raw)
        : JSON.parse(raw);
      return value && typeof value === "object" ? value : null;
    } catch (_) { return null; }
  };
  const currentConversation = () => state?.active || "";
  const currentMode = () => state?.mode || document.body?.dataset?.appMode || "chat";
  const isCode = () => currentMode() === "code";
  const callback = (method, args = []) => new Promise(resolve => {
    try {
      if (typeof bridge?.[method] !== "function") return resolve(null);
      bridge[method](...args, raw => resolve(parse(raw) || {}));
    } catch (_) { resolve(null); }
  });
  const memoryCallback = (method, args = []) => new Promise(resolve => {
    try {
      if (typeof memory?.[method] !== "function") return resolve(null);
      memory[method](...args, raw => resolve(parse(raw) || {}));
    } catch (_) { resolve(null); }
  });

  function closeContextMenu() {
    setContextOpen(false);
  }

  function positionPopover(trigger, popover) {
    if (!trigger || !popover || popover.hidden) return;
    const rect = trigger.getBoundingClientRect();
    const spaceAbove = rect.top - 72;
    const spaceBelow = window.innerHeight - rect.bottom - 16;
    const openUp = spaceAbove >= 260 || spaceAbove >= spaceBelow;
    popover.style.top = openUp ? "auto" : "calc(100% + 10px)";
    popover.style.bottom = openUp ? "calc(100% + 10px)" : "auto";
    popover.style.maxHeight = `${Math.max(220, Math.floor(openUp ? spaceAbove : spaceBelow))}px`;
  }

  function setContextOpen(open) {
    contextOpen = Boolean(open && isCode());
    const trigger = $("code-context-trigger"), popover = $("code-context-popover");
    trigger?.setAttribute("aria-expanded", String(contextOpen));
    if (popover) {
      popover.hidden = !contextOpen;
      if (contextOpen) {
        popover.scrollTop = 0;
        positionPopover(trigger, popover);
      }
    }
    showContextSection("");
  }

  function showContextSection(section) {
    for (const id of ["code-context-picker"]) {
      const element = $(id);
      if (element) element.hidden = id !== `code-context-${section}`;
    }
    if ($("code-context-main")) $("code-context-main").hidden = section === "picker";
    if (section === "picker") $("code-context-search")?.focus();
    if (section === "picker") searchContext(
      $("code-context-search")?.value || "",
      document.querySelector("[data-context-kind].active")?.dataset.contextKind || ""
    );
  }

  function renderContextChips() {
    const strip = $("code-context-chips");
    if (!strip) return;
    const refs = Array.isArray(state?.code_context_refs) ? state.code_context_refs : [];
    strip.hidden = !isCode() || !refs.length;
    strip.replaceChildren();
    refs.forEach(ref => {
      const chip = text("span", "", "code-context-chip");
      chip.title = ref.path || ref.label || "";
      chip.append(text("span", contextIcons[ref.kind] || "•", "code-context-chip-icon"), text("span", ref.label || ref.path || t("上下文")));
      const remove = text("button", "×", "code-context-chip-remove");
      remove.type = "button";
      remove.setAttribute("aria-label", t("移除 {label}", {label: ref.label || ref.path || t("上下文")}));
      remove.onclick = () => bridge?.removeCodeContextRef?.(ref.id);
      chip.append(remove);
      strip.append(chip);
    });
  }

  function renderCodeMode() {
    const mode = codeModes[state?.code_mode] ? state.code_mode : "implement";
    const badge = $("code-active-mode-badge"), label = $("code-active-mode-label");
    if (badge) badge.hidden = !isCode() || mode === "implement";
    if (label) label.textContent = t(codeModes[mode]);
    document.querySelectorAll("[data-code-mode]").forEach(item => {
      const active = item.dataset.codeMode === mode;
      item.classList.toggle("active", active);
      item.setAttribute("aria-checked", String(active));
    });
  }

  function renderContextMenu() {
    const trigger = $("code-context-trigger"), search = $("code-web-search");
    if (trigger) trigger.hidden = !isCode();
    if (search) search.checked = state?.code_web_search !== false;
    const attach = $("attach");
    if (attach) attach.hidden = isCode();
  }

  function renderMemory() {
    const list = $("code-memory-list"), badge = $("code-memory-badge");
    if (!list) return;
    const entries = Array.isArray(memoryState?.entries) ? memoryState.entries : [];
    const filtered = memoryFilter === "all" ? entries : entries.filter(item => item.kind === memoryFilter);
    if (badge) {
      badge.textContent = entries.length ? String(entries.length) : "";
      badge.hidden = !isCode() || !entries.length;
    }
    const docs = $("code-memory-repo-docs");
    if (docs) {
      const repoDocs = memoryState?.repo_docs || [];
      docs.hidden = !repoDocs.length;
      docs.textContent = repoDocs.length ? t("已自动载入：{docs}", {docs: repoDocs.join("、")}) : "";
    }
    const project = $("code-memory-project");
    if (project) project.textContent = memoryState?.project_name || state?.active_project || t("尚未选择项目");
    list.replaceChildren();
    if (!filtered.length) {
      list.append(text("p", t("暂无工程记忆。"), "code-memory-empty"));
      return;
    }
    filtered.forEach(entry => {
      const card = text("article", "", "code-memory-card");
      const head = text("div", "", "code-memory-card-head");
      head.append(text("span", t(memoryKinds[entry.kind] || entry.kind), `code-memory-kind code-memory-kind-${entry.kind}`), text("strong", entry.title || t("未命名规则")));
      card.append(head, text("p", entry.content || ""));
      const actions = text("div", "", "code-memory-card-actions");
      const lock = text("button", entry.locked ? t("已锁定") : t("未锁定"), "text-button");
      lock.type = "button";
      lock.onclick = () => memoryCallback("setCodeMemoryLocked", [entry.id, !entry.locked]).then(refreshMemory);
      const remove = text("button", t("删除"), "text-button");
      remove.type = "button";
      remove.disabled = Boolean(entry.locked);
      remove.onclick = () => memoryCallback("deleteCodeMemory", [entry.id]).then(refreshMemory);
      actions.append(lock, remove);
      card.append(actions);
      list.append(card);
    });
  }

  function refreshMemory() {
    if (!memory || !isCode()) return;
    memoryCallback("codeSnapshot").then(result => {
      if (result?.ok !== false) {
        memoryState = result || {entries: []};
        renderMemory();
      }
    });
  }

  function searchContext(query, kind = "", targetId = "code-context-results") {
    if (!isCode()) return;
    clearTimeout(contextTimer);
    const searchKey = `${kind}\u0000${query}`;
    contextQuery = searchKey;
    contextTimer = setTimeout(async () => {
      const result = await callback("searchCodeContext", [query]);
      const container = $(targetId);
      if (!container || contextQuery !== searchKey) return;
      container.replaceChildren();
      const items = (result?.items || []).filter(item => !kind || item.kind === kind);
      if (!items.length) {
        container.append(text("p", t("没有匹配的仓库上下文。"), "code-context-empty"));
        return;
      }
      items.forEach(item => {
        const row = text("button", "", "code-context-result");
        row.type = "button";
        row.setAttribute("role", "option");
        row.dataset.label = item.label || item.path || t("上下文");
        row.dataset.kind = item.kind || "";
        row.dataset.path = item.path || "";
        row.append(text("span", contextIcons[item.kind] || "•", "code-context-result-icon"), text("span", item.label || item.path || t("上下文")));
        row.title = item.path || "";
        row.onclick = () => addContext(item);
        container.append(row);
      });
    }, 100);
  }

  function addContext(item) {
    callback("addCodeContextRef", [item.kind, item.path, item.label]).then(result => {
      if (result?.ok !== false) closeContextMenu();
    });
  }

  function insertInput(value) {
    const input = $("input");
    if (!input) return;
    input.value = value;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    input.focus();
    input.selectionStart = input.selectionEnd = input.value.length;
  }

  function addQuickContext(kind) {
    if (kind === "at") {
      insertInput(`${$("input")?.value || ""}@`);
      closeContextMenu();
      return;
    }
    const item = kind === "git_diff"
      ? {kind: "git_diff", path: "git:diff", label: "@git:diff"}
      : {kind: "terminal", path: "terminal", label: "@terminal"};
    addContext(item);
  }

  function selectSlash(command) {
    if (command === "/compact") {
      insertInput(command);
      $("composer")?.requestSubmit();
    } else {
      insertInput(`${command} `);
    }
    closeContextMenu();
  }

  function mentionToken() {
    const input = $("input");
    if (!input || !isCode()) return null;
    const before = input.value.slice(0, input.selectionStart);
    const match = before.match(/(^|\s)@([^\s]*)$/);
    return match ? {query: match[2], start: before.length - match[2].length - 1, end: before.length} : null;
  }

  function onInput() {
    if (!isCode()) return;
    const input = $("input"), token = mentionToken();
    const slash = input?.value.match(/^\/([^\s]*)$/);
    const mention = Boolean(token);
    const slashPopover = $("code-slash-popover");
    if (slashPopover) slashPopover.hidden = !slash;
    if (slash) renderSlashMatches(slash[1]);
    if (mention) {
      const popover = $("code-mention-popover");
      if (popover) popover.hidden = false;
      searchContext(token.query, "", "code-mention-results");
    } else if ($("code-mention-popover")) $("code-mention-popover").hidden = true;
  }

  function renderSlashMatches(query) {
    const list = $("code-slash-results");
    if (!list) return;
    list.replaceChildren();
    [["/plan", "只读规划"], ["/review", "只读代码审查"], ["/test", "运行并修复测试"], ["/fix", "结合报错排错"], ["/compact", "压缩上下文"]] // i18n: keep (catalog keys; translated when rendered)
      .filter(([command]) => command.slice(1).startsWith(query))
      .forEach(([command, description]) => {
        const row = text("button", "", "code-slash-result");
        row.type = "button";
        row.append(text("strong", command), text("span", t(description)));
        row.onclick = () => selectSlash(command);
        list.append(row);
      });
  }

  function chooseMention() {
    const token = mentionToken(), first = $("code-mention-results")?.querySelector(".code-context-result");
    if (!token || !first) return false;
    first.click();
    const input = $("input");
    input.value = `${input.value.slice(0, token.start)}@${first.dataset.label} ${input.value.slice(token.end)}`;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    return true;
  }

  function onInputKeydown(event) {
    if (!isCode()) return false;
    const mention = mentionToken(), slash = $("input")?.value.match(/^\/([^\s]*)$/);
    const popover = mention ? $("code-mention-popover") : slash ? $("code-slash-popover") : null;
    if (!popover || popover.hidden) return false;
    const rows = [...popover.querySelectorAll("button:not(:disabled)")];
    if (event.key === "Escape") { event.preventDefault(); popover.hidden = true; return true; }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const current = rows.indexOf(document.activeElement);
      rows[(current + (event.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length]?.focus();
      return true;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      event.preventDefault();
      if (mention) chooseMention();
      else rows[0]?.click();
      return true;
    }
    return false;
  }

  function syncMode(mode) {
    const code = mode === "code";
    document.querySelector(".brand-subtitle").textContent = code ? copy.brand : mode === "writing" ? t("学术写作") : t("流萤陪伴");
    document.querySelector(".writing-folder-actions").setAttribute("aria-label", code ? t("代码项目操作") : t("写作项目操作"));
    for (const id of ["new-project-folder", "welcome-new-folder", "open-project-folder", "welcome-open-folder"]) {
      const button = document.getElementById(id);
      if (!button) continue;
      const creating = id.includes("new");
      const label = code ? (creating ? copy.newProject : copy.openProject) : (creating ? t("新建项目") : t("打开本地项目"));
      button.querySelector("span").textContent = label;
      button.title = label;
    }
    const trigger = $("code-permission-trigger"), railToggle = $("code-terminal-toggle");
    if (trigger) trigger.hidden = !code;
    if (railToggle) railToggle.hidden = !code;
    if (!code) {
      setPermissionOpen(false);
      closeContextMenu();
      if ($("code-mention-popover")) $("code-mention-popover").hidden = true;
      if ($("code-slash-popover")) $("code-slash-popover").hidden = true;
      if ($("code-approval-dock")) $("code-approval-dock").hidden = true;
      window.FireflyWritingPane?.setTerminalOpen?.(false);
    }
    renderContextChips();
    renderContextMenu();
    renderCodeMode();
    renderMemory();
    renderPermission();
    renderApproval();
    renderTerminal();
  }

  function setPermissionOpen(open) {
    permissionOpen = Boolean(open && currentMode() === "code");
    const trigger = $("code-permission-trigger"), popover = $("code-permission-popover");
    trigger?.classList.toggle("is-open", permissionOpen);
    trigger?.setAttribute("aria-expanded", String(permissionOpen));
    if (popover) {
      popover.hidden = !permissionOpen;
      if (permissionOpen) positionPopover(trigger, popover);
    }
  }

  function currentPermission() {
    return state?.code_permission_mode === "turbo" ? "turbo" : "request_review";
  }

  function renderPermission() {
    const mode = currentPermission();
    const trigger = $("code-permission-trigger"), label = $("code-permission-label");
    const badge = $("code-permission-settings-badge"), saveDefault = $("code-permission-save-default");
    if (trigger) trigger.hidden = currentMode() !== "code";
    if (label) label.textContent = t(permissionLabels[mode]);
    if (badge) badge.hidden = !state?.code_permission_from_settings;
    if (saveDefault) saveDefault.checked = Boolean(state?.code_permission_from_settings);
    document.querySelectorAll("[data-permission-mode]").forEach(option => {
      const active = option.dataset.permissionMode === mode;
      option.setAttribute("aria-checked", String(active));
      option.classList.toggle("active", active);
    });
  }

  function selectPermission(mode) {
    if (!["request_review", "turbo"].includes(mode)) return;
    const saveDefault = Boolean($("code-permission-save-default")?.checked);
    if (state) {
      state.code_permission_mode = mode;
      state.code_permission_from_settings = saveDefault;
    }
    renderPermission();
    setPermissionOpen(false);
    try { bridge?.setCodePermissionMode?.(mode, saveDefault); } catch (_) {}
  }

  function renderApproval() {
    const dock = $("code-approval-dock"), approval = pendingApproval;
    const visible = currentMode() === "code" && Boolean(approval)
      && Boolean(currentConversation()) && approval.conversation_id === currentConversation();
    if (!dock) return;
    dock.hidden = !visible;
    if (!visible) {
      dock.replaceChildren();
      approvalLocked = false;
      return;
    }
    dock.replaceChildren();
    const card = document.createElement("article");
    card.id = "code-approval-card";
    card.className = "code-approval-card";
    const header = text("header", "", "code-approval-header");
    header.append(text("strong", t("需要确认执行终端命令")),
      text("span", t(riskLabels[approval.risk?.level] || "风险未知"), `code-risk-badge code-risk-${approval.risk?.level || "medium"}`));
    card.append(header);
    const command = document.createElement("pre");
    command.className = "code-approval-command";
    command.append(text("code", approval.command || ""));
    card.append(command);
    const meta = text("div", "", "code-approval-meta");
    meta.append(text("span", t("工作目录：{cwd}", {cwd: approval.cwd || t("未指定")})));
    if (approval.reason) meta.append(text("span", t("原因：{reason}", {reason: approval.reason})));
    if (approval.risk?.reason) meta.append(text("span", t("风险说明：{reason}", {reason: approval.risk.reason})));
    card.append(meta);
    const note = document.createElement("textarea");
    note.id = "code-approval-note";
    note.rows = 2;
    note.maxLength = 1000;
    note.placeholder = t("可选：填写拒绝原因或替代指令…");
    note.disabled = approvalLocked;
    card.append(note);
    const actions = text("div", "", "code-approval-actions");
    const resolve = (action, prefix = "", noteValue = "") => {
      if (approvalLocked) return;
      approvalLocked = true;
      actions.querySelectorAll("button").forEach(button => { button.disabled = true; });
      try { bridge?.resolveApproval?.(approval.call_id, action, prefix, noteValue); } catch (_) {}
    };
    const allow = document.createElement("button");
    allow.type = "button"; allow.className = "primary-button"; allow.textContent = t("允许一次");
    allow.onclick = () => resolve("allow_once");
    actions.append(allow);
    if (approval.suggested_prefix && approval.risk?.level !== "high") {
      const prefix = document.createElement("button");
      prefix.type = "button"; prefix.className = "secondary-button";
      prefix.textContent = t('本会话允许 "{prefix}"', {prefix: approval.suggested_prefix});
      prefix.onclick = () => resolve("allow_prefix", approval.suggested_prefix);
      actions.append(prefix);
    }
    const deny = document.createElement("button");
    deny.type = "button"; deny.className = "code-approval-deny"; deny.textContent = t("拒绝");
    deny.onclick = () => resolve("deny", "", note.value.trim());
    actions.append(deny);
    card.append(actions);
    dock.append(card);
  }

  function renderBackgroundRunBanner() {
    const banner = $("background-run-banner");
    if (!banner) return;
    const approvalId = pendingApproval?.conversation_id;
    const busyId = state?.busy && state.busy !== state.active ? state.busy : "";
    const target = approvalId || busyId;
    const visible = Boolean(target && (target !== state?.active || currentMode() !== "code"));
    banner.hidden = !visible;
    if (!visible) {
      banner.replaceChildren();
      return;
    }
    const title = conversationTitles.get(target);
    const label = title ? t("「{title}」", {title}) + " " : "";
    const message = approvalId
      ? t("另一会话{label}正在等待终端命令审批", {label})
      : t("另一会话{label}{state}", {label, state: state?.compacting ? t("正在整理上下文…") : t("正在执行中…")});
    banner.replaceChildren(text("span", message, "background-run-message"));
    const jump = text("button", t("切回会话"), "secondary-button");
    jump.type = "button";
    jump.dataset.bgAction = "jump";
    jump.onclick = () => bridge?.selectConversation?.(target);
    banner.append(jump);
    if (!state?.compacting || state?.busy) {
      const stop = text("button", stopRequested ? t("正在停止…") : t("停止执行"), "code-approval-deny");
      stop.type = "button";
      stop.dataset.bgAction = "stop";
      stop.disabled = stopRequested;
      stop.onclick = () => {
        if (stopRequested) return;
        stopRequested = true;
        renderBackgroundRunBanner();
        setTimeout(() => {
          try { bridge?.cancelRequest?.(); } catch (_) {}
        }, 0);
      };
      banner.append(stop);
    }
  }

  function terminalItem(log) {
    const status = statusLabels[log.status] ? log.status : "failed";
    const item = document.createElement("details");
    item.className = `code-terminal-item code-terminal-${status}`;
    const summary = document.createElement("summary");
    const duration = Number(log.duration_ms);
    summary.append(text("span", t(statusLabels[status]), "code-terminal-status"),
      text("code", log.command || t("未命名命令"), "code-terminal-command"),
      text("span", `${log.exit_code == null ? "—" : t("退出码 {code}", {code: log.exit_code})} · ${Number.isFinite(duration) ? `${duration} ms` : "—"}`, "code-terminal-summary-meta"));
    item.append(summary);
    const body = text("div", "", "code-terminal-item-body");
    body.append(text("div", t("工作目录：{cwd}", {cwd: log.cwd || t("未指定")}), "code-terminal-cwd"));
    const output = document.createElement("pre");
    output.className = "code-terminal-output";
    output.textContent = log.output || (status === "running" ? t("正在接收输出…") : t("无输出"));
    const copy = document.createElement("button");
    copy.type = "button"; copy.className = "text-button code-terminal-copy"; copy.textContent = t("复制输出");
    copy.onclick = event => {
      event.preventDefault(); event.stopPropagation();
      window.fireflyCopyText?.(log.output || "").then(ok => {
        copy.textContent = ok ? t("已复制") : t("复制失败");
        setTimeout(() => { copy.textContent = t("复制输出"); }, 1200);
      });
    };
    body.append(copy, output);
    item.append(body);
    item.open = status === "running" || status === "failed" || status === "timeout";
    return item;
  }

  function renderTerminal() {
    const list = $("code-terminal-list"), badge = $("code-terminal-badge"), code = currentMode() === "code";
    if (badge) {
      const running = terminalLogs.filter(log => log.status === "running").length;
      badge.textContent = running ? t("{count} 运行", {count: running}) : terminalLogs.length ? String(terminalLogs.length) : "";
      badge.hidden = !code || !terminalLogs.length;
    }
    if (!list) return;
    list.replaceChildren();
    if (!terminalLogs.length) {
      list.append(text("p", t("本会话尚未执行终端命令。"), "code-terminal-empty"));
      return;
    }
    terminalLogs.forEach(log => list.append(terminalItem(log)));
  }

  function onApproval(raw) {
    pendingApproval = parse(raw);
    approvalLocked = false;
    if (state) state.pending_approval = pendingApproval;
    renderApproval();
    renderBackgroundRunBanner();
  }

  function onTerminal(raw) {
    const payload = parse(raw);
    if (!payload || (payload.conversation_id && payload.conversation_id !== currentConversation())) return;
    terminalLogs = Array.isArray(payload.logs) ? payload.logs : [];
    renderTerminal();
  }

  function syncState(next) {
    const previousProject = state?.active_project;
    const previousMode = state?.mode;
    state = next || null;
    for (const conversation of state?.conversations || []) {
      if (conversation?.id) conversationTitles.set(conversation.id, conversation.title || "");
    }
    if (state?.pending_approval) {
      pendingApproval = state.pending_approval;
    } else if (!state?.busy) {
      pendingApproval = null;
    } else if (pendingApproval && state.mode === "code" && state.active === pendingApproval.conversation_id) {
      pendingApproval = null;
    }
    if (!state?.busy) stopRequested = false;
    if (Array.isArray(state?.terminal_logs)) terminalLogs = state.terminal_logs;
    const active = Boolean(state?.busy && state.busy === state.active && !state.compacting);
    const send = $("send"), stop = $("stop");
    if (send) send.hidden = active;
    if (stop) {
      if (!state?.busy) stopRequested = false;
      stop.hidden = !active;
      stop.disabled = !active || stopRequested;
      stop.classList.toggle("is-cancelling", stopRequested);
      stop.title = stopRequested ? t("正在停止当前执行…") : t("停止当前执行");
      stop.setAttribute("aria-label", stopRequested ? t("正在停止当前执行") : t("停止生成"));
    }
    renderPermission(); renderApproval(); renderBackgroundRunBanner(); renderTerminal();
    renderContextChips(); renderContextMenu(); renderCodeMode(); renderMemory();
    if (previousProject !== state?.active_project || previousMode !== state?.mode) refreshMemory();
  }

  function bind(nextBridge) {
    if (nextBridge) bridge = nextBridge;
    if (bound) return;
    bound = true;
    $("code-permission-trigger")?.addEventListener("click", event => {
      event.stopPropagation();
      closeContextMenu();
      setPermissionOpen(!permissionOpen);
    });
    $("code-permission-close")?.addEventListener("click", () => setPermissionOpen(false));
    document.querySelectorAll("[data-permission-mode]").forEach(option =>
      option.addEventListener("click", () => selectPermission(option.dataset.permissionMode)));
    $("stop")?.addEventListener("click", () => {
      if (!state?.busy || stopRequested) return;
      stopRequested = true; syncState(state);
      try { bridge?.cancelRequest?.(); } catch (_) {}
    });
    $("code-terminal-clear")?.addEventListener("click", () => {
      try { bridge?.clearTerminalLogs?.(); } catch (_) {}
      terminalLogs = []; renderTerminal();
    });
    $("code-terminal-close")?.addEventListener("click", () => window.FireflyWritingPane?.setTerminalOpen?.(false, true));
    $("code-context-trigger")?.addEventListener("click", event => {
      event.stopPropagation();
      setPermissionOpen(false);
      setContextOpen(!contextOpen);
    });
    window.addEventListener("resize", () => {
      if (contextOpen) positionPopover($("code-context-trigger"), $("code-context-popover"));
      if (permissionOpen) positionPopover($("code-permission-trigger"), $("code-permission-popover"));
    });
    $("code-context-close")?.addEventListener("click", closeContextMenu);
    document.querySelectorAll("[data-context-action]").forEach(button => button.addEventListener("click", () => {
      const action = button.dataset.contextAction;
      if (action === "repo") showContextSection("picker");
    }));
    $("code-context-picker-back")?.addEventListener("click", () => showContextSection(""));
    $("code-context-search")?.addEventListener("input", event => searchContext(
      event.target.value,
      document.querySelector("[data-context-kind].active")?.dataset.contextKind || ""
    ));
    document.querySelectorAll("[data-context-kind]").forEach(button => button.addEventListener("click", () => {
      document.querySelectorAll("[data-context-kind]").forEach(item => item.classList.toggle("active", item === button));
      searchContext($("code-context-search")?.value || "", button.dataset.contextKind || "");
    }));
    $("code-context-upload")?.addEventListener("click", () => {
      try { bridge?.selectFiles?.(); } catch (_) {}
      closeContextMenu();
    });
    document.querySelectorAll("[data-context-quick]").forEach(button => button.addEventListener("click", () => addQuickContext(button.dataset.contextQuick)));
    document.querySelectorAll("[data-context-command]").forEach(button => button.addEventListener("click", () => selectSlash(button.dataset.contextCommand)));
    $("code-web-search")?.addEventListener("change", event => {
      if (state) state.code_web_search = event.target.checked;
      bridge?.setCodeWebSearch?.(event.target.checked);
    });
    $("code-active-mode-open")?.addEventListener("click", event => {
      event.stopPropagation();
      setPermissionOpen(false);
      setContextOpen(true);
    });
    $("code-active-mode-clear")?.addEventListener("click", () => {
      if (state) state.code_mode = "implement";
      bridge?.setCodeMode?.("implement");
      renderCodeMode();
      closeContextMenu();
    });
    document.querySelectorAll("[data-code-mode]").forEach(button => button.addEventListener("click", () => {
      const mode = button.dataset.codeMode;
      if (state) state.code_mode = mode;
      bridge?.setCodeMode?.(mode);
      renderCodeMode();
      closeContextMenu();
    }));
    $("code-memory-refresh")?.addEventListener("click", refreshMemory);
    document.querySelectorAll("[data-memory-kind]").forEach(button => button.addEventListener("click", () => {
      memoryFilter = button.dataset.memoryKind;
      document.querySelectorAll("[data-memory-kind]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
      renderMemory();
    }));
    $("code-memory-form")?.addEventListener("submit", event => {
      event.preventDefault();
      const form = event.target, data = new FormData(form);
      memoryCallback("upsertCodeMemory", [data.get("kind"), String(data.get("title") || "").trim(), String(data.get("content") || "").trim(), data.get("locked") === "on", ""]).then(result => {
        if (result?.ok !== false) { form.reset(); refreshMemory(); }
      });
    });
    document.addEventListener("click", event => {
      if (permissionOpen && !$("code-permission-popover")?.contains(event.target)
          && !$("code-permission-trigger")?.contains(event.target)) setPermissionOpen(false);
      if (contextOpen && !$("code-context-popover")?.contains(event.target)
          && !$("code-context-trigger")?.contains(event.target)
          && !$("code-active-mode-badge")?.contains(event.target)) closeContextMenu();
      if (!$("code-mention-popover")?.hidden && !$("code-mention-popover")?.contains(event.target)
          && !$("input")?.contains(event.target)) $("code-mention-popover").hidden = true;
      if (!$("code-slash-popover")?.hidden && !$("code-slash-popover")?.contains(event.target)
          && !$("input")?.contains(event.target)) $("code-slash-popover").hidden = true;
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && permissionOpen) setPermissionOpen(false);
      if (event.key === "Escape" && contextOpen) closeContextMenu();
      if (event.key === "Escape" && !$("code-mention-popover")?.hidden) $("code-mention-popover").hidden = true;
      if (event.key === "Escape" && !$("code-slash-popover")?.hidden) $("code-slash-popover").hidden = true;
    });
    renderPermission(); renderApproval(); renderBackgroundRunBanner(); renderTerminal();
    renderContextChips(); renderContextMenu(); renderCodeMode(); renderMemory();
  }

  function bindMemory(nextMemory) {
    memory = nextMemory;
    memory?.changed?.connect?.(refreshMemory);
    refreshMemory();
  }

  return {bind, bindMemory, copy, isProjectMode, onApproval, onInput, onInputKeydown, onTerminal, syncMode, syncState};
})();
