"use strict";
// Platform-aware shortcut labels. The platform comes from the Python session
// payload (``sys.platform``); the page never sniffs the user agent.
window.FireflyPlatform = (() => {
  const MACOS = "darwin";

  function isMac(platform) {
    return platform === MACOS;
  }

  function modifier(platform) {
    return isMac(platform) ? "⌘" : "Ctrl";
  }

  // "⌘N" on macOS, "Ctrl N" elsewhere.
  function plain(platform, key) {
    return isMac(platform) ? `⌘${key}` : `Ctrl ${key}`;
  }

  // "⌘+Enter" on macOS, "Ctrl + Enter" elsewhere.
  function plus(platform, key) {
    return isMac(platform) ? `⌘+${key}` : `Ctrl + ${key}`;
  }

  function apply(platform, root) {
    const doc = root || (typeof document !== "undefined" ? document : null);
    if (!doc) return;
    if (doc.body) doc.body.dataset.platform = isMac(platform) ? MACOS : "other";
    const plainNodes = doc.querySelectorAll ? doc.querySelectorAll("[data-shortcut]") : [];
    for (let index = 0; index < plainNodes.length; index += 1) {
      const node = plainNodes[index];
      node.textContent = plain(platform, node.getAttribute("data-shortcut") || "");
    }
    const plusNodes = doc.querySelectorAll ? doc.querySelectorAll("[data-shortcut-plus]") : [];
    for (let index = 0; index < plusNodes.length; index += 1) {
      const node = plusNodes[index];
      node.textContent = plus(platform, node.getAttribute("data-shortcut-plus") || "");
    }
  }

  return { isMac, modifier, plain, plus, apply };
})();
