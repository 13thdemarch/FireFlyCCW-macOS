// Behaviour check for the transcript skip zone required by the language switch.
// The element is built from the real `<section id="messages">` opening tag in
// index.html, so the check fails if the marker is removed from the markup.
// Run: node tests/i18n_switch_check.cjs
"use strict";

const fs = require("fs");
const path = require("path");

const WEB = path.join(__dirname, "..", "src", "fireflyccw", "conversation", "web");
const INDEX = fs.readFileSync(path.join(WEB, "index.html"), "utf8");
const RUNTIME = fs.readFileSync(path.join(WEB, "i18n.js"), "utf8");

const CATALOG = { "保存": "Save", "字体大小": "Font size" };

// --- minimal fake DOM -------------------------------------------------------

function textNode(value) {
  return { nodeType: 3, nodeValue: value, childNodes: [], parentNode: null };
}

function matchesSelector(el, selector) {
  if (selector[0] === ".") {
    const classes = " " + (el.getAttribute("class") || "") + " ";
    return classes.includes(" " + selector.slice(1) + " ");
  }
  if (selector[0] === "[") {
    return el.getAttribute(selector.slice(1, -1)) !== null;
  }
  return el.tagName === selector.toUpperCase();
}

function findElement(root, selector) {
  for (const child of root.childNodes || []) {
    if (child.nodeType !== 1) continue;
    if (matchesSelector(child, selector)) return child;
    const nested = findElement(child, selector);
    if (nested) return nested;
  }
  return null;
}

function element(tagName, attributes, children) {
  const el = {
    nodeType: 1,
    tagName: tagName.toUpperCase(),
    nodeName: tagName.toUpperCase(),
    childNodes: [],
    parentNode: null,
    attributes: Object.assign({}, attributes || {}),
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(this.attributes, name)
        ? this.attributes[name]
        : null;
    },
    setAttribute(name, value) {
      this.attributes[name] = String(value);
    },
    appendChild(child) {
      child.parentNode = this;
      this.childNodes.push(child);
      return child;
    },
    querySelector(selector) {
      return findElement(this, selector);
    },
    get children() {
      return this.childNodes.filter((child) => child.nodeType === 1);
    },
    append() {
      for (const child of arguments) this.appendChild(child);
    },
    replaceChildren() {
      this.childNodes = [];
    },
    insertBefore(node, reference) {
      const index = this.childNodes.indexOf(reference);
      node.parentNode = this;
      if (index < 0) this.childNodes.push(node);
      else this.childNodes.splice(index, 0, node);
    },
    remove() {
      if (this.parentNode) {
        const index = this.parentNode.childNodes.indexOf(this);
        if (index >= 0) this.parentNode.childNodes.splice(index, 1);
      }
    },
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
    dataset: {},
    get textContent() {
      return this.childNodes.map((child) => child.nodeValue || "").join("");
    },
    set textContent(value) {
      this.childNodes = [];
      this.appendChild(textNode(String(value)));
    },
  };
  Object.defineProperty(el, "title", {
    get() {
      return this.getAttribute("title") || "";
    },
    set(value) {
      this.setAttribute("title", value);
    },
  });
  (children || []).forEach((child) => el.appendChild(child));
  return el;
}

function collectTextNodes(root) {
  const found = [];
  (function visit(node) {
    if (node.nodeType === 3) {
      found.push(node);
      return;
    }
    (node.childNodes || []).forEach(visit);
  })(root);
  return found;
}

function fakeDocument(children) {
  const doc = {
    nodeType: 9,
    childNodes: [],
    documentElement: { lang: "zh-CN" },
    createTreeWalker(root) {
      const nodes = collectTextNodes(root);
      let index = 0;
      return {
        nextNode() {
          return index < nodes.length ? nodes[index++] : null;
        },
      };
    },
    querySelectorAll(selector) {
      const found = [];
      (function visit(node) {
        for (const child of node.childNodes || []) {
          if (child.nodeType !== 1) continue;
          if (matchesSelector(child, selector)) found.push(child);
          visit(child);
        }
      })(doc);
      return found;
    },
  };
  (children || []).forEach((child) => {
    child.parentNode = doc;
    doc.childNodes.push(child);
  });
  return doc;
}

function load(doc) {
  const sandboxWindow = {};
  new Function("window", "document", RUNTIME)(sandboxWindow, doc);
  if (!sandboxWindow.FlyI18n) throw new Error("i18n.js did not define window.FlyI18n");
  return sandboxWindow.FlyI18n;
}

// --- assertions -------------------------------------------------------------

let failures = 0;

function check(name, run) {
  try {
    run();
    console.log("ok - " + name);
  } catch (error) {
    failures += 1;
    console.error("FAIL - " + name + "\n  " + (error && error.message));
  }
}

function assertEqual(actual, expected, label) {
  if (actual !== expected) {
    throw new Error(
      (label ? label + ": " : "") +
        "expected " + JSON.stringify(expected) + ", got " + JSON.stringify(actual)
    );
  }
}

const SECTION_TAG = /<section\b[^>]*\bid="messages"[^>]*>/.exec(INDEX);
if (!SECTION_TAG) {
  console.error("FAIL - index.html has no <section id=\"messages\">");
  process.exit(1);
}

const attributes = {};
const attributePattern = /([A-Za-z0-9:-]+)(?:="([^"]*)")?/g;
let attributeMatch;
while ((attributeMatch = attributePattern.exec(SECTION_TAG[0]))) {
  attributes[attributeMatch[1]] =
    attributeMatch[2] === undefined ? "" : attributeMatch[2];
}

check("the transcript container is marked data-i18n-skip", () => {
  if (!Object.prototype.hasOwnProperty.call(attributes, "data-i18n-skip")) {
    throw new Error('index.html <section id="messages"> lacks data-i18n-skip');
  }
});

// Transcript text equal to a catalog key, a sibling paragraph as the control.
const transcriptText = textNode("保存");
const transcript = element("section", attributes, [
  element("div", { class: "message" }, [transcriptText]),
]);
const ordinaryText = textNode("保存");
const ordinary = element("p", {}, [ordinaryText]);
const fly = load(fakeDocument([transcript, ordinary]));
fly.setCatalog({ language: "en-US", catalog: CATALOG });

fly.apply();
check("apply leaves transcript text untouched when it equals a catalog key", () =>
  assertEqual(transcriptText.nodeValue, "保存"));
check("apply still translates text outside the transcript", () =>
  assertEqual(ordinaryText.nodeValue, "Save"));

fly.setCatalog({ language: "zh-CN", catalog: {} });
fly.apply();
check("switching back to zh-CN keeps the transcript untouched", () =>
  assertEqual(transcriptText.nodeValue, "保存"));


// --- app.js behaviour: boot reveal is idempotent, switch repaints screens ---

const APP = fs.readFileSync(path.join(WEB, "app.js"), "utf8");

function extractFunction(source, name) {
  const start = source.indexOf("function " + name + "(");
  if (start === -1) throw new Error("app.js has no function " + name);
  let depth = 0;
  for (let index = start; index < source.length; index += 1) {
    const char = source[index];
    if (char === "{") depth += 1;
    else if (char === "}") {
      depth -= 1;
      if (depth === 0) return source.slice(start, index + 1);
    }
  }
  throw new Error("unbalanced braces in function " + name);
}

check("revealPageAfterI18n reveals once and is idempotent", () => {
  const source = extractFunction(APP, "revealPageAfterI18n");
  const win = {
    clears: 0,
    clearTimeout() { this.clears += 1; },
  };
  const doc = { documentElement: { hidden: true } };
  const run = new Function(
    "window",
    "document",
    "$",
    "let i18nBootFallback = 5;\nlet pageRevealed = false;\n" +
      source +
      "\nrevealPageAfterI18n();\nrevealPageAfterI18n();" +
      "\nreturn { hidden: document.documentElement.hidden, clears: window.clears, focused: window.focused };"
  );
  const result = run(win, doc, id => ({ focus() { win.focused = id; } }));
  assertEqual(result.hidden, false, "documentElement.hidden");
  assertEqual(result.clears, 1, "clearTimeout calls");
  assertEqual(result.focused, "input", "boot focus only after reveal");
});

function loadRepaint(state, providers) {
  const source = extractFunction(APP, "repaintTranslatedSurfaces");
  const calls = [];
  const stubs = {
    renderAvatarCompanionModel: () => calls.push("avatar"),
    renderSearchKey: (provider) => calls.push("search:" + provider),
    renderLiteratureKey: (id) => calls.push("literature:" + id),
    renderModelRouting: () => calls.push("routing"),
    renderProviders: () => calls.push("providers"),
    updateCurrentModelLabel: () => calls.push("current-model"),
    refreshStorageLists: () => calls.push("storage"),
  };
  const names = Object.keys(stubs);
  const run = new Function(
    "settingsState",
    "literatureProviders",
    ...names,
    source + "\nrepaintTranslatedSurfaces();"
  );
  run(state, providers, ...names.map((name) => stubs[name]));
  return calls;
}

check("the switch repaints every mounted composed-string surface", () => {
  const calls = loadRepaint(
    { search: {}, literature: {} },
    { openalex: "openalex", crossref: "crossref" }
  );
  assertEqual(
    calls.join(","),
    [
      "avatar",
      "search:keenable",
      "search:tavily",
      "literature:openalex",
      "literature:crossref",
      "routing",
      "providers",
      "current-model",
      "storage",
    ].join(","),
    "repaint call order"
  );
});

check("the switch repaint is a no-op before the settings snapshot loads", () => {
  assertEqual(loadRepaint(null, {}).length, 0, "calls without settingsState");
});


// --- behaviour: the switch ends with the document translated -----------------

const SWITCH_CATALOG = { "未配置": "Not configured" };

function switchPayload(language, catalog) {
  return JSON.stringify({ language, catalog });
}

function makeSwitch(fly, repaint, refresh) {
  const source = extractFunction(APP, "applyI18nCatalog");
  return new Function(
    "FlyI18n",
    "repaintTranslatedSurfaces",
    "refreshDynamicHints",
    source + "\nreturn applyI18nCatalog;"
  )(fly, repaint, refresh || (() => {}));
}

check("the switch translates a composed surface into English", () => {
  const surfaceText = textNode("未配置");
  const surface = element("div", {}, [surfaceText]);
  const fly = load(fakeDocument([surface]));
  fly.setCatalog({ language: "zh-CN", catalog: {} });
  const applySwitch = makeSwitch(fly, () => {
    // The repaint helpers compose literal Chinese before the catalog swap.
    surfaceText.nodeValue = "未配置";
  });
  applySwitch(switchPayload("en-US", SWITCH_CATALOG));
  assertEqual(surfaceText.nodeValue, "Not configured", "composed text");
});

check("a populated English catalog round-trips back to Chinese", () => {
  const surface = element("div", {}, [textNode("未配置")]);
  const fly = load(fakeDocument([surface]));
  fly.setCatalog({ language: "zh-CN", catalog: {} });
  const applySwitch = makeSwitch(fly, () => {
    // Real repaint helpers compose with the active language and replace the
    // text node, so the switch must install the catalog before repainting.
    const current = fly.t("未配置");
    surface.textContent = current;
  });
  applySwitch(switchPayload("en-US", SWITCH_CATALOG));
  assertEqual(surface.textContent, "Not configured", "English first");
  applySwitch(switchPayload("zh-CN", {}));
  assertEqual(surface.textContent, "未配置", "back to Chinese");
});

check("a surface composed after the switch translates lazily", () => {
  const firstText = textNode("未配置");
  const fly = load(fakeDocument([element("div", {}, [firstText])]));
  const applySwitch = makeSwitch(fly, () => {});
  applySwitch(switchPayload("en-US", SWITCH_CATALOG));

  // A dialog opened after the switch composes a brand-new node.
  const lazyText = textNode("未配置");
  const lazyPanel = element("div", {}, [lazyText]);
  fly.apply(fakeDocument([lazyPanel]));
  assertEqual(lazyText.nodeValue, "Not configured", "lazy surface");
});

check("the switch restores a state-derived model label and tooltip", () => {
  const label = element("span", { class: "model-label" }, [textNode("选择模型")]);
  const button = element("button", { "data-i18n-title": "" }, [label]);
  button.id = "model";
  const fly = load(fakeDocument([button]));
  fly.setCatalog({ language: "zh-CN", catalog: {} });
  fly.apply();

  const settingsState = {
    profiles: [{ id: "p1", name: "Provider" }],
    selections: { chat: { profile_id: "p1", model: "m1" } },
  };
  const state = { mode: "chat", model: "m1" };
  const source = extractFunction(APP, "updateCurrentModelLabel");
  const update = new Function(
    "$",
    "t",
    "translateSurface",
    "settingsState",
    "state",
    source + "\nreturn updateCurrentModelLabel;"
  )(
    (id) => (id === "model" ? button : null),
    fly.t,
    (scope) => fly.apply(scope),
    settingsState,
    state
  );
  const applySwitch = makeSwitch(fly, () => {}, update);

  applySwitch(switchPayload("en-US", Object.assign({}, SWITCH_CATALOG, {
    "选择模型": "Select a model",
    "当前模型：{model} · 点击切换": "Current model: {model} · Click to switch",
  })));
  assertEqual(label.textContent, "Provider · m1", "English label");
  assertEqual(
    button.getAttribute("title"),
    "Current model: Provider · m1 · Click to switch",
    "English tooltip"
  );
  applySwitch(switchPayload("zh-CN", {}));
  assertEqual(label.textContent, "Provider · m1", "Chinese label");
  assertEqual(
    button.getAttribute("title"),
    "当前模型：Provider · m1 · 点击切换",
    "Chinese tooltip"
  );
});

check("the switch restores theme toggle hints after a toggle in English", () => {
  const button = element("button", {
    "data-i18n-title": "",
    "data-i18n-aria": "",
    title: "切换浅色主题",
    "aria-label": "切换浅色主题",
  });
  button.id = "theme-toggle";
  const fly = load(fakeDocument([button]));
  fly.setCatalog({ language: "zh-CN", catalog: {} });
  fly.apply();

  const preferencesState = { theme: "dark" };
  const source = extractFunction(APP, "refreshPreferenceHints");
  const refresh = new Function(
    "$",
    "t",
    "preferencesState",
    source + "\nreturn refreshPreferenceHints;"
  )(
    (id) => (id === "theme-toggle" ? button : null),
    fly.t,
    preferencesState
  );
  const applySwitch = makeSwitch(fly, () => {}, refresh);
  const catalog = {
    "切换浅色主题": "Switch to light theme",
    "切换深色主题": "Switch to dark theme",
  };

  applySwitch(switchPayload("en-US", catalog));
  assertEqual(button.getAttribute("title"), "Switch to light theme", "English dark hint");

  // Toggling the theme while English is active rewrites the hint outside the
  // switch; the next switch must recompose it instead of adopting the English.
  preferencesState.theme = "light";
  button.title = fly.t("切换深色主题");
  button.setAttribute("aria-label", button.title);
  applySwitch(switchPayload("zh-CN", {}));
  assertEqual(button.getAttribute("title"), "切换深色主题", "Chinese light hint");
  assertEqual(button.getAttribute("aria-label"), "切换深色主题", "Chinese aria-label");
});

check("the switch restores the greeting and history after English", () => {
  const greeting = element("div");
  const companion = {
    card: element("section"),
    badge: element("span"),
    message: element("p"),
    subtitle: element("p"),
    atmosphere: element("p"),
  };
  const history = element("div");
  const listHeading = element("h2");
  const newChat = element("button", {}, [element("span")]);
  const elements = {
    greeting,
    subtitle: companion.subtitle,
    "welcome-atmosphere": companion.atmosphere,
    "companion-card": companion.card,
    "companion-badge": companion.badge,
    "companion-message": companion.message,
    history,
    "list-heading": listHeading,
    new: newChat,
  };
  const doc = fakeDocument([greeting, companion.card, history, listHeading, newChat]);
  doc.createElement = (tag) => element(tag);
  doc.createElementNS = (namespace, tag) => element(tag);
  const fly = load(doc);
  fly.setCatalog({ language: "zh-CN", catalog: {} });
  fly.apply();

  const state = {
    mode: "chat",
    active: "c1",
    conversations: [{ id: "c1", title: "旧会话", mode: "chat" }],
  };
  const source = [
    "updateCompanionPresence",
    "timeGreeting",
    "renderHistory",
    "historyRow",
    "conversationActions",
    "conversationAction",
  ].map((name) => extractFunction(APP, name)).join("\n");
  const chrome = new Function(
    "$",
    "t",
    "document",
    "window",
    "state",
    "bridge",
    "isProjectMode",
    "expandedProjects",
    "lastHistoryProject",
    "activeRename",
    "suspendingRename",
    "beginConversationRename",
    source + "\nreturn { renderChrome() { updateCompanionPresence(state); renderHistory(); } };"
  )(
    (id) => elements[id] || null,
    fly.t,
    doc,
    {},
    state,
    {},
    () => false,
    new Map(),
    null,
    null,
    false,
    () => {}
  );
  const applySwitch = makeSwitch(fly, () => {}, chrome.renderChrome);
  const greetingKeys = [
    "深夜也别忘了给自己留一点温柔。",
    "早安，今天也慢慢来就好。",
    "上午好，灵感正在悄悄靠近。",
    "午后好，和我一起把思绪理清吧。",
    "晚上好，今天辛苦了，我在这里。",
    "夜深了，先让心绪安静下来吧。",
  ];
  const catalog = { "归档": "Archive" };
  for (const key of greetingKeys) catalog[key] = "Greeting";

  applySwitch(switchPayload("en-US", catalog));
  assertEqual(greeting.textContent, "Greeting", "English greeting");
  function historyAction(title) {
    const actions = [];
    (function visit(node) {
      for (const child of node.childNodes || []) {
        if (child.nodeType !== 1) continue;
        if ((child.className || "").split(" ").includes("history-action")) actions.push(child);
        visit(child);
      }
    })(history);
    return actions.find((action) => action.getAttribute("title") === title);
  }
  assertEqual(Boolean(historyAction("Archive")), true, "English history action");

  applySwitch(switchPayload("zh-CN", {}));
  assertEqual(greeting.textContent, fly.t(greeting.textContent), "Chinese greeting");
  assertEqual(/[\u4e00-\u9fff]/.test(greeting.textContent), true, "greeting is Chinese");
  assertEqual(Boolean(historyAction("归档")), true, "Chinese history action");
});

if (failures > 0) {
  console.error(failures + " i18n switch check(s) failed");
  process.exit(1);
}
console.log("PASS i18n switch");
