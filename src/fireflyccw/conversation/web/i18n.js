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
    if (typeof document !== "undefined" && document && document.documentElement) {
      document.documentElement.lang = activeLanguage;
    }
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
    let record = textOriginals.get(node);
    if (record === undefined) {
      record = { original: value, applied: undefined };
      textOriginals.set(node, record);
    } else if (record.applied !== undefined && value !== record.applied) {
      // The app rewrote the node after our last pass. The new value is the
      // source text in the active language, so keep it as the restore point
      // instead of snapping the node back to the first value we ever saw.
      record.original = value;
    }
    const original = record.original;
    // Markup indentation is part of the node value but not of the key, so the
    // surrounding whitespace is kept verbatim around the translated core.
    const trimmed = original.trim();
    const start = original.indexOf(trimmed);
    const translated =
      original.slice(0, start) + t(trimmed) + original.slice(start + trimmed.length);
    if (translated !== value) node.nodeValue = translated;
    record.applied = node.nodeValue;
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
  // value so zh-CN can restore it without a reverse lookup. An attribute the
  // app rewrites after load becomes the new source instead of being reset to
  // the first value we saw.
  function applyAttribute(element, attribute, key) {
    if (!isElement(element) || !attribute) return;
    let stash = attributeOriginals.get(element);
    if (!stash) {
      stash = {};
      attributeOriginals.set(element, stash);
    }
    const current = getAttribute(element, attribute);
    let record = stash[attribute];
    if (!record) {
      record = { original: current, applied: undefined };
      stash[attribute] = record;
    } else if (record.applied !== undefined && current !== record.applied) {
      record.original = current;
    }
    const original = record.original;
    const source = original !== null && original !== "" ? original : key;
    if (source === null || source === undefined || source === "") {
      record.applied = current;
      return;
    }
    const translated = t(source);
    setAttribute(element, attribute, translated);
    record.applied = translated;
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
