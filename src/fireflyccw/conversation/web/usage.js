/* Local ledger UI. Names are always text nodes, never HTML. */
(() => {
  window.FlyI18n = window.FlyI18n || {t: (text, params) => String(text).replace(
    /\{([A-Za-z_]\w*)\}/g, (match, key) => params && key in params ? params[key] : match)};
  const t = window.FlyI18n.t;
  const $ = id => document.getElementById(id);
  let bridge, year, month, selected = "", monthRequest = 0, dayRequest = 0;
  const full = value => Number(value).toLocaleString("zh-CN");
  const short = value => value >= 1e6 ? `${(value / 1e6).toFixed(1)}M`
    : value >= 1e3 ? `${(value / 1e3).toFixed(1)}K` : String(value);
  const node = (tag, text = "", className = "") => {
    const element = document.createElement(tag);
    element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  const number = (value, tag = "strong") => {
    const element = node(tag, short(value));
    element.title = full(value);
    return element;
  };
  function status(message = "") {
    $("usage-status").textContent = message;
    $("usage-status").hidden = !message;
  }
  function parse(raw) {
    try {
      const value = JSON.parse(raw);
      if (value.ok) return value;
      status(value.error || t("无法读取 Token 统计。"));
    } catch {
      status(t("无法读取 Token 统计，请重新打开此页面。"));
    }
    return null;
  }
  function metric(label, value, note = "") {
    const card = node("div", "", "usage-metric");
    card.append(node("span", label), number(value), node("small", note));
    return card;
  }
  function overview(value) {
    return [
      metric(t("总 Token"), value.total_tokens),
      metric(t("输入 Token"), value.input_tokens),
      metric(t("输出 Token"), value.output_tokens),
      metric(t("调用次数"), value.calls),
    ];
  }
  function selectDay(stamp) {
    status();
    selected = stamp;
    const request = ++dayRequest;
    $("usage-day-title").textContent = stamp;
    $("usage-day-detail").dataset.date = stamp;
    $("usage-day-detail").setAttribute("aria-busy", "true");
    $("usage-day-summary").replaceChildren();
    $("usage-breakdown").hidden = true;
    $("usage-empty").hidden = true;
    $("usage-estimated").hidden = true;
    document.querySelectorAll(".usage-day").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.date === stamp));
    });
    bridge.dayDetail(stamp, raw => {
      if (request !== dayRequest || stamp !== selected) return;
      $("usage-day-detail").setAttribute("aria-busy", "false");
      const value = parse(raw);
      if (!value) return;
      $("usage-day-summary").replaceChildren(...overview(value));
      $("usage-estimated").hidden = !value.estimated_calls;
      $("usage-estimated").textContent = t("含 {count} 次本地估算", {count: full(value.estimated_calls)});
      $("usage-empty").hidden = Boolean(value.calls);
      $("usage-breakdown").hidden = !value.calls;
      $("usage-periods").replaceChildren(...value.periods.map(period => {
        const item = node("div", "", "usage-period");
        item.append(node("span", period.label), number(period.total_tokens),
          node("small", t("{share}% · {count} 次", {share: period.share, count: full(period.calls)})));
        item.title = t("输入 {input} / 输出 {output}", {input: full(period.input_tokens), output: full(period.output_tokens)});
        return item;
      }));
      const peak = Math.max(...value.hourly.map(hour => hour.total_tokens));
      $("usage-hourly").replaceChildren(...value.hourly.map(hour => {
        const item = node("div", "", "usage-hour");
        item.tabIndex = 0;
        item.title = t("{label}–{hour}:00 · {tokens} Token · {count} 次", {label: hour.label, hour: String(hour.hour + 1).padStart(2, "0"), tokens: full(hour.total_tokens), count: full(hour.calls)});
        item.setAttribute("aria-label", item.title);
        const track = node("div", "", "usage-hour-track");
        const bar = node("div", "", "usage-hour-bar");
        bar.style.height = `${peak ? hour.total_tokens * 100 / peak : 0}%`;
        item.classList.toggle("active", hour.total_tokens > 0);
        item.classList.toggle("peak", peak > 0 && hour.total_tokens === peak);
        track.append(bar);
        item.append(track, node("span", String(hour.hour).padStart(2, "0")));
        return item;
      }));
      renderGroups("usage-models", value.by_model, item => item.model,
        item => `${item.provider ? `${item.provider} · ` : ""}${t("输入 {input} / 输出 {output} · {count} 次", {input: full(item.input_tokens), output: full(item.output_tokens), count: full(item.calls)})}`);
      renderGroups("usage-locations", value.by_location, item => item.label,
        item => t("输入 {input} / 输出 {output} · {count} 次", {input: full(item.input_tokens), output: full(item.output_tokens), count: full(item.calls)}));
      $("usage-truncated").hidden = !value.records_truncated;
      $("usage-records").replaceChildren(...value.records.map(record => {
        const row = node("div", "", "usage-record");
        const heading = node("div", "", "usage-record-heading");
        heading.append(node("time", record.time), node("strong", record.model));
        heading.append(node("span", record.estimated ? t("本地估算") : t("API 实报"),
          record.estimated ? "usage-badge" : "usage-note"));
        row.append(heading, node("div", record.location, "usage-note"),
          node("div", t("输入 {input} / 输出 {output} / 总计 {total}", {input: full(record.input_tokens), output: full(record.output_tokens), total: full(record.total_tokens)}), "usage-record-tokens"));
        return row;
      }));
    });
  }
  function renderGroups(id, groups, label, note) {
    $(id).replaceChildren(...groups.map(item => {
      const row = node("div", "", "usage-group");
      const heading = node("div", "", "usage-group-heading");
      heading.append(node("strong", label(item)), number(item.total_tokens));
      const progress = document.createElement("progress");
      progress.max = 100;
      progress.value = item.share;
      progress.setAttribute("aria-label", t("{label}：{share}%", {label: label(item), share: item.share}));
      row.append(heading, progress, node("small", `${note(item)} · ${item.share}%`));
      return row;
    }));
  }
  function refresh() {
    if (!bridge || !year) return;
    const request = ++monthRequest;
    ++dayRequest;
    $("usage-day-detail").setAttribute("aria-busy", "true");
    status();
    $("usage-month-label").textContent = t("{year} 年 {month} 月", {year, month});
    $("usage-prev").disabled = year === 1970 && month === 1;
    $("usage-next").disabled = year === 2100 && month === 12;
    bridge.monthSummary(year, month, raw => {
      if (request !== monthRequest) return;
      const value = parse(raw);
      if (!value) {
        $("usage-heatmap").replaceChildren();
        $("usage-summary").replaceChildren();
        $("usage-day-summary").replaceChildren();
        $("usage-breakdown").hidden = true;
        $("usage-estimated").hidden = true;
        $("usage-empty").hidden = true;
        $("usage-day-title").textContent = "";
        $("usage-day-detail").setAttribute("aria-busy", "false");
        return;
      }
      const inputOutput = metric(t("输入 / 输出"), value.input_tokens, "");
      inputOutput.querySelector("strong").append(node("span", " / "), number(value.output_tokens, "span"));
      $("usage-summary").replaceChildren(
        metric(t("本月总用量"), value.total_tokens, value.estimated_calls ? t("含 {count} 次估算", {count: full(value.estimated_calls)}) : "Token"),
        inputOutput, metric(t("调用次数"), value.calls, t("模型调用")),
        metric(t("活跃天数"), value.active_days, value.peak_tokens
          ? t("峰值 {date} · {tokens}", {date: value.peak_date.slice(5), tokens: short(value.peak_tokens)}) : t("本月暂无记录")),
      );
      const cells = [];
      const now = new Date();
      const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
      for (let index = 0; index < value.first_weekday; index++) {
        const spacer = node("span");
        spacer.setAttribute("aria-hidden", "true");
        cells.push(spacer);
      }
      for (const day of value.days) {
        const button = node("button", "", `usage-day level-${day.level}`);
        button.classList.toggle("today", day.date === today);
        if (day.date === today) button.setAttribute("aria-current", "date");
        button.type = "button";
        button.dataset.date = day.date;
        button.title = t("{date} · {tokens} Token · {count} 次调用", {date: day.date, tokens: full(day.total_tokens), count: full(day.calls)});
        button.setAttribute("aria-label", button.title);
        button.append(node("span", String(day.day)));
        if (day.total_tokens > 0) button.append(number(day.total_tokens, "small"));
        button.onclick = () => selectDay(day.date);
        cells.push(button);
      }
      $("usage-heatmap").replaceChildren(...cells);
      selectDay(value.days.some(day => day.date === selected) ? selected : value.default_selected_date);
    });
  }
  function open() {
    const now = new Date();
    year = now.getFullYear();
    month = now.getMonth() + 1;
    selected = "";
    refresh();
  }
  function move(offset) {
    const next = new Date(year, month - 1 + offset, 1);
    if (next.getFullYear() < 1970 || next.getFullYear() > 2100) return;
    year = next.getFullYear();
    month = next.getMonth() + 1;
    selected = "";
    $("usage-heatmap").replaceChildren();
    $("usage-breakdown").hidden = true;
    refresh();
  }
  $("usage-prev").onclick = () => move(-1);
  $("usage-next").onclick = () => move(1);
  $("usage-today").onclick = open;
  window.usageUI = {
    bind(value) {
      bridge = value;
      bridge?.updated.connect(() => {
        if ($("settings-dialog").open && !$("usage-settings").hidden) refresh();
      });
    },
    open, refresh,
  };
})();
