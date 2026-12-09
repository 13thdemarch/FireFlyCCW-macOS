"use strict";
// String-as-key translation for the Qt web UI. Chinese source strings are the
// keys; the English catalog arrives from preferences.i18nCatalog(). A miss (or
// a catalog value of "") keeps the Chinese source, and every translated text
// node / attribute keeps its original so switching back to zh-CN restores the
// markup exactly. This file has no dependencies and no boot-time side effects,
// so it can load before the rest of the app.
(() => {
  if (typeof window === "undefined" || !window) return;

  const DEFAULT_LANGUAGE = "zh-CN";
  const ENGLISH = "en-US";
  const SHOW_TEXT = 4; // NodeFilter.SHOW_TEXT, kept numeric for harnesses without the global
  const SKIP_TAGS = new Set(["script", "style", "code", "pre"]);
  const ATTRIBUTE_FLAGS = [
    { name: "title", domAttribute: "title" },
    { name: "aria", domAttribute: "aria-label" },
    { name: "placeholder", domAttribute: "placeholder" },
  ];
  const PLACEHOLDER = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g;

  let activeLanguage = DEFAULT_LANGUAGE;
  let catalog = {};
  const textOriginals = new WeakMap();
  const attributeOriginals = new WeakMap();

  const isObject = value =>
    !!value && typeof value === "object" && !Array.isArray(value);

  const isElement = value => !!value && value.nodeType === 1;

  const tagName = element => {
    if (!isElement(element)) return "";
    return String(element.tagName || element.nodeName || "").toLowerCase();
  };

  const getAttribute = (element, name) => {
    if (!isElement(element) || typeof element.getAttribute !== "function") return null;
    return element.getAttribute(name);
  };

  const setAttribute = (element, name, value) => {
    if (isElement(element) && typeof element.setAttribute === "function") {
      element.setAttribute(name, value);
    }
  };

  function substitute(text, params) {
    if (!params) return text;
    return text.replace(PLACEHOLDER, (match, name) =>
      Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match
    );
  }

  function t(text, params) {
    const source = text === null || text === undefined ? "" : String(text);
    let translated = source;
    if (activeLanguage === ENGLISH && Object.prototype.hasOwnProperty.call(catalog, source)) {
      const mapped = catalog[source];
      if (typeof mapped === "string" && mapped !== "") translated = mapped;
    }
    return substitute(translated, params);
  }

  function setCatalog(payload) {
    const next = isObject(payload) ? payload : {};
    activeLanguage = next.language === ENGLISH ? ENGLISH : DEFAULT_LANGUAGE;
    catalog = {};
    if (!isObject(next.catalog)) return;
    const entries = Object.keys(next.catalog);
    for (let index = 0; index < entries.length; index += 1) {
      const key = entries[index];
      const value = next.catalog[key];
      if (typeof value === "string") catalog[key] = value;
    }
  }

  function language() {
    return activeLanguage;
  }

  function insideSkippedRegion(node) {
    let element = node.parentNode;
    while (isElement(element)) {
      if (SKIP_TAGS.has(tagName(element))) return true;
      if (getAttribute(element, "data-i18n-skip") !== null) return true;
      element = element.parentNode;
    }
    return false;
  }

  function translateTextNode(node) {
    const value = node.nodeValue;
    if (typeof value !== "string" || value.trim() === "") return;
    if (insideSkippedRegion(node)) return;
    let original = textOriginals.get(node);
    if (original === undefined) {
      original = value;
      textOriginals.set(node, original);
    }
    // Markup indentation is part of the node value but not of the key, so the
    // surrounding whitespace is kept verbatim around the translated core.
    const trimmed = original.trim();
    const start = original.indexOf(trimmed);
    const translated =
      original.slice(0, start) + t(trimmed) + original.slice(start + trimmed.length);
    if (translated !== value) node.nodeValue = translated;
  }

  function walkTextNodes(root) {
    if (!root || typeof root.createTreeWalker !== "function") return;
    const whatToShow =
      typeof NodeFilter !== "undefined" && NodeFilter && NodeFilter.SHOW_TEXT
        ? NodeFilter.SHOW_TEXT
        : SHOW_TEXT;
    const walker = root.createTreeWalker(root, whatToShow);
    if (!walker || typeof walker.nextNode !== "function") return;
    let node = walker.nextNode();
    while (node) {
      translateTextNode(node);
      node = walker.nextNode();
    }
  }

  // Translates one DOM attribute from `key`, stashing the pre-translation
  // value once so zh-CN can restore it without a reverse lookup.
  function applyAttribute(element, attribute, key) {
    if (!isElement(element) || !attribute) return;
    let stash = attributeOriginals.get(element);
    if (!stash) {
      stash = {};
      attributeOriginals.set(element, stash);
    }
    let original;
    if (Object.prototype.hasOwnProperty.call(stash, attribute)) {
      original = stash[attribute];
    } else {
      original = getAttribute(element, attribute);
      stash[attribute] = original;
    }
    const source = original !== null && original !== "" ? original : key;
    if (source === null || source === undefined || source === "") return;
    setAttribute(element, attribute, t(source));
  }

  function collectElements(root, selector) {
    if (!root || typeof root.querySelectorAll !== "function") return [];
    const found = root.querySelectorAll(selector);
    const elements = [];
    for (let index = 0; found && index < found.length; index += 1) {
      elements.push(found[index]);
    }
    return elements;
  }

  function applyAttributes(root) {
    ATTRIBUTE_FLAGS.forEach(flag => {
      const selector = `[data-i18n-${flag.name}]`;
      collectElements(root, selector).forEach(element => {
        const explicit = getAttribute(element, `data-i18n-${flag.name}`);
        const key = explicit !== null && explicit !== ""
          ? explicit
          : getAttribute(element, flag.domAttribute);
        applyAttribute(element, flag.domAttribute, key);
      });
    });
  }

  function apply(root) {
    const scope = root || document;
    if (!scope) return;
    walkTextNodes(scope);
    applyAttributes(scope);
  }

  window.FlyI18n = {
    t,
    setCatalog,
    language,
    apply,
    applyAttribute,
  };
})();
