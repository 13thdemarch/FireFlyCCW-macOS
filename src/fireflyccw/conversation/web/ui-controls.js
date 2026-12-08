"use strict";

window.FireflyBridgeUtils = (() => {
  function parseBridgeJson(raw, fallback = null) {
    if (raw == null || raw === "") return fallback;
    if (typeof raw === "object") return raw;
    if (typeof raw !== "string") return fallback;
    try {
      const parsed = JSON.parse(raw);
      return parsed === undefined ? fallback : parsed;
    } catch (err) {
      console.warn?.("[FireflyBridge] Malformed JSON payload:", err);
      return fallback;
    }
  }
  return {parseBridgeJson};
})();

window.fireflyUI = (() => {
  window.FlyI18n = window.FlyI18n || {t: (text, params) => String(text).replace(
    /\{([A-Za-z_]\w*)\}/g, (match, key) => params && key in params ? params[key] : match)};
  const t = window.FlyI18n.t;
  const nativeConfirm = window.confirm;
  const selectProto = HTMLSelectElement.prototype;
  const valueDesc = Object.getOwnPropertyDescriptor(selectProto, "value");
  const indexDesc = Object.getOwnPropertyDescriptor(selectProto, "selectedIndex");

  let openMenu = null;
  let confirmResolver = null;

  function el(tag, text = "", className = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function svgIcon(paths, className = "") {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    if (className) svg.setAttribute("class", className);
    for (const d of paths) {
      const path = document.createElementNS(svg.namespaceURI, "path");
      path.setAttribute("d", d);
      svg.append(path);
    }
    return svg;
  }

  /* ── Custom Confirm Dialog ── */
  function finishConfirm(result) {
    const dialog = document.getElementById("confirm-dialog");
    const resolve = confirmResolver;
    confirmResolver = null;
    if (dialog?.open) dialog.close();
    if (resolve) resolve(Boolean(result));
  }

  function setupConfirmDialog() {
    const dialog = document.getElementById("confirm-dialog");
    if (!dialog || dialog.dataset.bound === "true") return;
    dialog.dataset.bound = "true";
    document.getElementById("confirm-cancel")?.addEventListener("click", () => finishConfirm(false));
    document.getElementById("confirm-close")?.addEventListener("click", () => finishConfirm(false));
    document.getElementById("confirm-ok")?.addEventListener("click", () => finishConfirm(true));
    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      finishConfirm(false);
    });
    dialog.addEventListener("click", event => {
      if (event.target === dialog) finishConfirm(false);
    });
  }

  function confirmAction(options) {
    const opts = typeof options === "string" ? {message: options} : (options || {});
    const message = opts.message || t("确定继续此操作吗？");
    // Honor test stubs if tests override window.confirm.
    if (window.confirm !== nativeConfirm) {
      return Promise.resolve(Boolean(window.confirm(opts.legacyPrompt || message)));
    }
    const dialog = document.getElementById("confirm-dialog");
    if (!dialog) {
      return Promise.resolve(Boolean(nativeConfirm(message)));
    }
    setupConfirmDialog();
    if (confirmResolver) finishConfirm(false);

    const titleEl = document.getElementById("confirm-title");
    const msgEl = document.getElementById("confirm-message");
    const detailEl = document.getElementById("confirm-detail");
    const okBtn = document.getElementById("confirm-ok");
    const cancelBtn = document.getElementById("confirm-cancel");

    if (titleEl) titleEl.textContent = opts.title || t("确认操作");
    if (msgEl) msgEl.textContent = message;
    if (detailEl) {
      detailEl.textContent = opts.detail || "";
      detailEl.hidden = !opts.detail;
    }
    if (okBtn) {
      okBtn.textContent = opts.confirmText || t("确定");
      okBtn.classList.toggle("danger-button", Boolean(opts.danger));
      okBtn.classList.toggle("primary-button", !opts.danger);
    }
    if (cancelBtn) cancelBtn.textContent = opts.cancelText || t("取消");
    dialog.dataset.tone = opts.danger ? "danger" : "default";

    return new Promise(resolve => {
      confirmResolver = resolve;
      if (!dialog.open) dialog.showModal();
      (opts.danger ? cancelBtn : okBtn)?.focus();
    });
  }

  /* ── Custom Select Dropdown ── */
  function closeOpenMenu(restoreFocus = false) {
    if (!openMenu) return;
    const current = openMenu;
    openMenu = null;
    current.close(restoreFocus);
  }

  function positionMenu(trigger, menu) {
    const rect = trigger.getBoundingClientRect();
    const margin = 8;
    const gap = 5;
    const viewportW = window.innerWidth;
    const viewportH = window.innerHeight;
    const hostDialog = menu.parentElement?.tagName === "DIALOG" ? menu.parentElement : null;
    const hostRect = hostDialog ? hostDialog.getBoundingClientRect() : null;
    const scaleX = hostDialog && hostDialog.offsetWidth ? hostRect.width / hostDialog.offsetWidth : 1;
    const scaleY = hostDialog && hostDialog.offsetHeight ? hostRect.height / hostDialog.offsetHeight : 1;
    const bounds = hostRect
      ? {
          left: Math.max(margin, hostRect.left + margin),
          right: Math.min(viewportW - margin, hostRect.right - margin),
          top: Math.max(margin, hostRect.top + margin),
          bottom: Math.min(viewportH - margin, hostRect.bottom - margin),
        }
      : { left: margin, right: viewportW - margin, top: margin, bottom: viewportH - margin };
    const boundsW = Math.max(136, bounds.right - bounds.left);
    const width = Math.min(Math.max(rect.width, 136), boundsW);
    menu.style.minWidth = `${Math.round(rect.width / scaleX)}px`;
    menu.style.maxWidth = `${Math.round(Math.min(Math.max(width, 280), boundsW) / scaleX)}px`;
    menu.style.left = "0px";
    menu.style.top = "0px";

    // Probe the actual fixed containing-block origin (backdrop-filter/transform on a parent <dialog>
    // turns that dialog's padding box into the containing block for position:fixed descendants).
    const originRect = menu.getBoundingClientRect();
    const menuRect = originRect;
    const spaceBelow = bounds.bottom - rect.bottom;
    const spaceAbove = rect.top - bounds.top;
    const flip = spaceBelow < Math.min(menuRect.height + gap, 220) && spaceAbove > spaceBelow;
    const maxHeight = Math.max(110, Math.min(280, (flip ? spaceAbove : spaceBelow) - gap));
    menu.style.maxHeight = `${Math.floor(maxHeight / scaleY)}px`;

    const finalRect = menu.getBoundingClientRect();
    let left = rect.left;
    if (left + finalRect.width > bounds.right) {
      left = Math.max(bounds.left, rect.right - finalRect.width);
    }
    left = Math.max(bounds.left, Math.min(left, bounds.right - finalRect.width));
    let top = flip
      ? rect.top - finalRect.height - gap
      : rect.bottom + gap;
    top = Math.max(bounds.top, Math.min(top, bounds.bottom - finalRect.height));

    menu.style.left = `${Math.round((left - originRect.left) / scaleX)}px`;
    menu.style.top = `${Math.round((top - originRect.top) / scaleY)}px`;
    menu.dataset.placement = flip ? "top" : "bottom";
  }

  function enhanceSelect(select) {
    if (!select || select.dataset.ffEnhanced === "true") return;
    select.dataset.ffEnhanced = "true";

    const wrapper = document.createElement("div");
    wrapper.className = "ff-select";
    if (select.id) wrapper.dataset.selectId = select.id;

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "ff-select-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    if (select.getAttribute("aria-label")) {
      trigger.setAttribute("aria-label", select.getAttribute("aria-label"));
    }

    const label = el("span", "", "ff-select-label");
    const chevron = svgIcon(["m7 10 5 5 5-5"], "ff-select-chevron");
    trigger.append(label, chevron);

    const parent = select.parentNode;
    parent.insertBefore(wrapper, select);
    select.classList.add("ff-select-native");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");
    wrapper.append(select, trigger);

    const menu = document.createElement("div");
    menu.className = "ff-select-menu";
    menu.setAttribute("role", "listbox");
    menu.hidden = true;
    if (select.id) menu.dataset.forSelect = select.id;

    let activeIndex = -1;
    let isOpen = false;

    function syncTrigger() {
      const selected = select.options[select.selectedIndex] || select.options[0];
      const text = selected ? selected.textContent.trim() : t("暂无记录");
      label.textContent = text;
      label.classList.toggle("is-placeholder", !selected);
      trigger.title = text;
      trigger.disabled = Boolean(select.disabled || !select.options.length);
      wrapper.hidden = Boolean(select.hidden);
      wrapper.classList.toggle("is-disabled", trigger.disabled);
    }

    function setActive(index) {
      const items = [...menu.querySelectorAll(".ff-select-option:not(:disabled)")];
      if (!items.length) return;
      const bounded = ((index % items.length) + items.length) % items.length;
      activeIndex = bounded;
      items.forEach((btn, idx) => btn.classList.toggle("is-active", idx === bounded));
      items[bounded].scrollIntoView({block: "nearest"});
    }

    function commitValue(value) {
      const changed = select.value !== value;
      valueDesc.set.call(select, value);
      syncTrigger();
      closeOpenMenu(true);
      if (changed) {
        select.dispatchEvent(new Event("change", {bubbles: true}));
      }
    }

    function buildMenu() {
      menu.replaceChildren();
      activeIndex = -1;
      const options = [...select.options];
      options.forEach((opt, idx) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ff-select-option";
        btn.setAttribute("role", "option");
        const isSelected = idx === select.selectedIndex;
        btn.setAttribute("aria-selected", String(isSelected));
        btn.disabled = Boolean(opt.disabled);
        btn.dataset.value = opt.value;
        btn.title = opt.textContent.trim();

        const text = el("span", opt.textContent.trim(), "ff-select-option-text");
        btn.append(text);
        if (isSelected) {
          btn.append(svgIcon(["m5 13 4 4L19 7"], "ff-select-check"));
          activeIndex = idx;
        }
        btn.addEventListener("pointerenter", () => {
          const enabled = [...menu.querySelectorAll(".ff-select-option:not(:disabled)")];
          const pos = enabled.indexOf(btn);
          if (pos !== -1) setActive(pos);
        });
        btn.addEventListener("click", event => {
          event.stopPropagation();
          if (!opt.disabled) commitValue(opt.value);
        });
        menu.append(btn);
      });
    }

    const controller = {
      trigger,
      menu,
      close(restoreFocus = false) {
        if (!isOpen) return;
        isOpen = false;
        menu.hidden = true;
        menu.remove();
        trigger.setAttribute("aria-expanded", "false");
        wrapper.classList.remove("is-open");
        if (restoreFocus && trigger.isConnected) trigger.focus();
      },
      reposition() {
        if (isOpen) positionMenu(trigger, menu);
      },
    };

    function open() {
      if (trigger.disabled || !select.options.length) return;
      if (openMenu && openMenu !== controller) closeOpenMenu(false);
      buildMenu();
      const hostDialog = select.closest("dialog[open]");
      (hostDialog || document.body).append(menu);
      menu.hidden = false;
      isOpen = true;
      openMenu = controller;
      trigger.setAttribute("aria-expanded", "true");
      wrapper.classList.add("is-open");
      positionMenu(trigger, menu);
      const selectedBtn = menu.querySelector('.ff-select-option[aria-selected="true"]');
      if (selectedBtn) {
        selectedBtn.scrollIntoView({block: "nearest"});
        const enabled = [...menu.querySelectorAll(".ff-select-option:not(:disabled)")];
        const pos = enabled.indexOf(selectedBtn);
        if (pos !== -1) setActive(pos);
      } else {
        setActive(0);
      }
    }

    trigger.addEventListener("click", event => {
      event.stopPropagation();
      if (isOpen) closeOpenMenu(true);
      else open();
    });

    trigger.addEventListener("keydown", event => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!isOpen) {
          open();
        } else {
          setActive(activeIndex + (event.key === "ArrowDown" ? 1 : -1));
        }
      } else if (event.key === "Enter" || event.key === " ") {
        if (isOpen) {
          event.preventDefault();
          const enabled = [...menu.querySelectorAll(".ff-select-option:not(:disabled)")];
          if (enabled[activeIndex]) commitValue(enabled[activeIndex].dataset.value);
        }
      } else if (event.key === "Escape" && isOpen) {
        event.preventDefault();
        event.stopPropagation();
        closeOpenMenu(true);
      } else if (event.key === "Tab" && isOpen) {
        closeOpenMenu(false);
      }
    });

    // Clicking an associated <label for="..."> opens/focuses the custom trigger.
    if (select.id) {
      document.querySelectorAll(`label[for="${CSS.escape(select.id)}"]`).forEach(lbl => {
        lbl.addEventListener("click", event => {
          event.preventDefault();
          if (!trigger.disabled) trigger.focus();
        });
      });
    }

    // Intercept programmatic .value and .selectedIndex writes so UI stays in sync.
    Object.defineProperty(select, "value", {
      configurable: true,
      get() { return valueDesc.get.call(this); },
      set(next) {
        valueDesc.set.call(this, next);
        syncTrigger();
      },
    });
    Object.defineProperty(select, "selectedIndex", {
      configurable: true,
      get() { return indexDesc.get.call(this); },
      set(next) {
        indexDesc.set.call(this, next);
        syncTrigger();
      },
    });

    select.addEventListener("change", syncTrigger);
    const observer = new MutationObserver(() => {
      syncTrigger();
      if (isOpen) {
        if (!select.options.length || select.disabled || select.hidden) closeOpenMenu(false);
        else { buildMenu(); positionMenu(trigger, menu); }
      }
    });
    observer.observe(select, {
      childList: true,
      subtree: true,
      characterData: true,
      attributes: true,
      attributeFilter: ["disabled", "hidden", "selected", "aria-label"],
    });

    syncTrigger();
  }

  function enhanceAll() {
    setupConfirmDialog();
    document.querySelectorAll("select").forEach(enhanceSelect);
  }

  document.addEventListener("pointerdown", event => {
    if (!openMenu) return;
    if (openMenu.trigger.contains(event.target) || openMenu.menu.contains(event.target)) return;
    closeOpenMenu(false);
  }, true);

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && openMenu) {
      event.preventDefault();
      event.stopPropagation();
      closeOpenMenu(true);
    }
  }, true);

  window.addEventListener("resize", () => closeOpenMenu(false));
  window.addEventListener("scroll", event => {
    if (openMenu && !openMenu.menu.contains(event.target)) closeOpenMenu(false);
  }, true);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", enhanceAll);
  } else {
    enhanceAll();
  }

  return {
    confirm: confirmAction,
    enhanceSelect,
    enhanceAll,
    closeMenus: () => closeOpenMenu(false),
  };
})();
