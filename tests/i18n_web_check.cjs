// Behaviour checks for src/fireflyccw/conversation/web/i18n.js.
// Run: node tests/i18n_web_check.cjs
"use strict";

const fs = require("fs");
const path = require("path");

const SOURCE = path.join(
  __dirname, "..", "src", "fireflyccw", "conversation", "web", "i18n.js"
);

const CATALOG = {
  "保存成功。": "Saved.",
  "字体大小": "Font size",
  "保存": "Save",
  "搜索会话": "Search conversations",
  "已删除 {n} 项。": "Deleted {n} items.",
  "GPT-4o": "",
};

// --- minimal fake DOM -------------------------------------------------------

function textNode(value) {
  return { nodeType: 3, nodeValue: value, childNodes: [], parentNode: null };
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
  };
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
      const match = /^\[([^\]=]+)\]$/.exec(selector);
      if (!match) throw new Error("fake DOM: unsupported selector " + selector);
      const name = match[1];
      const found = [];
      (function visit(node) {
        if (!node) return;
        if (
          node.nodeType === 1 &&
          Object.prototype.hasOwnProperty.call(node.attributes, name)
        ) {
          found.push(node);
        }
        (node.childNodes || []).forEach(visit);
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
  const source = fs.readFileSync(SOURCE, "utf8");
  new Function("window", "document", source)(sandboxWindow, doc);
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

// 1. translation, miss and intentionally-identical lookups.
{
  const fly = load(fakeDocument([element("p", {}, [textNode("保存成功。")])]));
  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  check("t translates a catalog hit", () => assertEqual(fly.t("保存成功。"), "Saved."));
  check("t returns the Chinese source on a miss", () => assertEqual(fly.t("未知"), "未知"));
  check("t leaves an intentionally identical entry untouched", () =>
    assertEqual(fly.t("GPT-4o"), "GPT-4o"));
  check("t substitutes placeholders", () =>
    assertEqual(fly.t("已删除 {n} 项。", { n: 3 }), "Deleted 3 items."));
  check("language reports the catalog language", () =>
    assertEqual(fly.language(), "en-US"));
}

// 2-4. text nodes, child preservation, Chinese restore, idempotency.
{
  const labelText = textNode("字体大小");
  const input = element("input", { type: "range" });
  const label = element("label", {}, [labelText, input]);
  const doc = fakeDocument([element("div", {}, [label])]);
  const fly = load(doc);
  fly.setCatalog({ language: "en-US", catalog: CATALOG });

  fly.apply();
  check("apply translates a label's text node", () =>
    assertEqual(labelText.nodeValue, "Font size"));
  check("apply keeps the input child of the label", () => {
    assertEqual(label.childNodes.length, 2, "child count");
    assertEqual(label.childNodes[1], input, "input still attached");
  });

  fly.apply();
  check("apply is idempotent", () =>
    assertEqual(labelText.nodeValue, "Font size"));

  fly.setCatalog({ language: "zh-CN" });
  fly.apply();
  check("switching back to zh-CN restores the original text", () =>
    assertEqual(labelText.nodeValue, "字体大小"));
  check("zh-CN restore keeps the input child", () =>
    assertEqual(label.childNodes.length, 2));

  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  fly.apply();
  check("re-applying English after the round trip still translates", () =>
    assertEqual(labelText.nodeValue, "Font size"));
}

// 5. whitespace-wrapped text nodes keep their surrounding whitespace.
{
  const wrappedText = textNode("\n    字体大小\n  ");
  const fly = load(fakeDocument([element("p", {}, [wrappedText])]));
  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  fly.apply();
  check("apply translates an indented text node and keeps the indentation", () =>
    assertEqual(wrappedText.nodeValue, "\n    Font size\n  "));
  fly.setCatalog({ language: "zh-CN" });
  fly.apply();
  check("zh-CN restores an indented text node exactly", () =>
    assertEqual(wrappedText.nodeValue, "\n    字体大小\n  "));
}

// 6. attribute pass.
{
  const buttonText = textNode("保存");
  const button = element("button", { title: "保存", "data-i18n-title": "" }, [buttonText]);
  const search = element("input", {
    placeholder: "搜索会话",
    "data-i18n-placeholder": "",
  });
  const icon = element("span", { "aria-label": "保存", "data-i18n-aria": "" });
  const fly = load(fakeDocument([element("div", {}, [button, search, icon])]));
  fly.setCatalog({ language: "en-US", catalog: CATALOG });

  fly.apply();
  check("apply translates data-i18n-title", () =>
    assertEqual(button.getAttribute("title"), "Save"));
  check("apply translates data-i18n-placeholder", () =>
    assertEqual(search.getAttribute("placeholder"), "Search conversations"));
  check("apply translates data-i18n-aria", () =>
    assertEqual(icon.getAttribute("aria-label"), "Save"));
  check("attribute pass also translates the button's text node", () =>
    assertEqual(buttonText.nodeValue, "Save"));

  fly.setCatalog({ language: "zh-CN" });
  fly.apply();
  check("zh-CN restores the title attribute", () =>
    assertEqual(button.getAttribute("title"), "保存"));
  check("zh-CN restores the placeholder attribute", () =>
    assertEqual(search.getAttribute("placeholder"), "搜索会话"));
  check("zh-CN restores the aria-label attribute", () =>
    assertEqual(icon.getAttribute("aria-label"), "保存"));
}

// 6b. an attribute the app updates after load keeps its new value.
{
  const search = element("input", {
    placeholder: "搜索会话",
    "data-i18n-placeholder": "",
  });
  const fly = load(fakeDocument([element("div", {}, [search])]));
  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  fly.apply();
  check("dynamic attribute is translated once", () =>
    assertEqual(search.getAttribute("placeholder"), "Search conversations"));
  search.setAttribute("placeholder", "Describe the next scene…");
  fly.apply();
  check("re-applying does not clobber an attribute set after load", () =>
    assertEqual(search.getAttribute("placeholder"), "Describe the next scene…"));
}

// 6c. the document language follows the catalog.
{
  const doc = fakeDocument([element("div")]);
  const fly = load(doc);
  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  check("setCatalog marks the document as English", () =>
    assertEqual(doc.documentElement.lang, "en-US"));
  fly.setCatalog({ language: "zh-CN" });
  check("setCatalog marks the document as Chinese", () =>
    assertEqual(doc.documentElement.lang, "zh-CN"));
}

// 7. skipped regions and content-free documents.
{
  const scriptText = textNode("保存成功。");
  const codeText = textNode("保存成功。");
  const skippedText = textNode("保存成功。");
  const normalText = textNode("保存成功。");
  const doc = fakeDocument([
    element("script", {}, [scriptText]),
    element("code", {}, [codeText]),
    element("div", { "data-i18n-skip": "" }, [skippedText]),
    element("p", {}, [normalText]),
  ]);
  const fly = load(doc);
  fly.setCatalog({ language: "en-US", catalog: CATALOG });
  fly.apply();
  check("apply skips <script>", () => assertEqual(scriptText.nodeValue, "保存成功。"));
  check("apply skips <code>", () => assertEqual(codeText.nodeValue, "保存成功。"));
  check("apply skips [data-i18n-skip]", () =>
    assertEqual(skippedText.nodeValue, "保存成功。"));
  check("apply still translates ordinary text", () =>
    assertEqual(normalText.nodeValue, "Saved."));

  const empty = load(fakeDocument([element("div")]));
  check("apply on a document without i18n attributes does not throw", () => {
    empty.setCatalog({ language: "en-US", catalog: CATALOG });
    empty.apply();
  });
}

// 8. corrupt payloads degrade instead of throwing.
{
  const fly = load(fakeDocument([element("section")]));
  check("setCatalog tolerates a null payload", () => {
    fly.setCatalog(null);
    assertEqual(fly.t("保存成功。"), "保存成功。", "identity after null payload");
  });
  check("setCatalog tolerates a corrupt catalog", () => {
    fly.setCatalog({ language: "en-US", catalog: "nope" });
    assertEqual(fly.t("保存成功。"), "保存成功。");
  });
}

if (failures > 0) {
  console.error(failures + " i18n web check(s) failed");
  process.exit(1);
}
console.log("PASS i18n web runtime");
