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
    createTreeWalker(root) {
      const nodes = collectTextNodes(root);
      let index = 0;
      return {
        nextNode() {
          return index < nodes.length ? nodes[index++] : null;
        },
      };
    },
    querySelectorAll() {
      return [];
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

if (failures > 0) {
  console.error(failures + " i18n switch check(s) failed");
  process.exit(1);
}
console.log("PASS i18n switch");
