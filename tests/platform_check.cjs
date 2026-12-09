// Behaviour checks for src/fireflyccw/conversation/web/platform.js.
// Run: node tests/platform_check.cjs
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");

const SOURCE = path.join(
  __dirname, "..", "src", "fireflyccw", "conversation", "web", "platform.js"
);

function shortcutNode(attribute, value) {
  return {
    attribute,
    value,
    textContent: value,
    getAttribute(name) {
      return name === this.attribute ? this.value : null;
    },
  };
}

const body = { dataset: {} };
const plainNode = shortcutNode("data-shortcut", "N");
const plusNode = shortcutNode("data-shortcut-plus", "Enter");
const document = {
  body,
  querySelectorAll(selector) {
    if (selector === "[data-shortcut]") return [plainNode];
    if (selector === "[data-shortcut-plus]") return [plusNode];
    return [];
  },
};

const window = {};
new Function("window", "document", fs.readFileSync(SOURCE, "utf8"))(window, document);
const platform = window.FireflyPlatform;
assert(platform, "platform.js must expose window.FireflyPlatform");

assert.strictEqual(platform.isMac("darwin"), true);
assert.strictEqual(platform.isMac("win32"), false);
assert.strictEqual(platform.plain("darwin", "N"), "⌘N");
assert.strictEqual(platform.plain("linux", "N"), "Ctrl N");
assert.strictEqual(platform.plus("darwin", "Enter"), "⌘+Enter");
assert.strictEqual(platform.plus("linux", "Enter"), "Ctrl + Enter");

platform.apply("darwin");
assert.strictEqual(body.dataset.platform, "darwin");
assert.strictEqual(plainNode.textContent, "⌘N");
assert.strictEqual(plusNode.textContent, "⌘+Enter");

platform.apply("linux");
assert.strictEqual(body.dataset.platform, "other");
assert.strictEqual(plainNode.textContent, "Ctrl N");
assert.strictEqual(plusNode.textContent, "Ctrl + Enter");

platform.apply("win32");
assert.strictEqual(plainNode.textContent, "Ctrl N");

console.log("platform checks passed");
