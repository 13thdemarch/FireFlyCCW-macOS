(() => {
  "use strict";
  window.FlyI18n = window.FlyI18n || {t: (text, params) => String(text).replace(
    /\{([A-Za-z_]\w*)\}/g, (match, key) => params && key in params ? params[key] : match)};
  const t = window.FlyI18n.t;
  const SVG = "http://www.w3.org/2000/svg";
  let sequence = 0;
  const titles = {
    weather: "天气", metrics: "数据概览", callout: "提示", cards: "推荐", // i18n: keep (catalog key; translated at use site)
    timeline: "时间线", checklist: "待办清单", chart: "数据趋势", kv: "信息摘要", tabs: "详情", // i18n: keep (catalog key; translated at use site)
  };

  function text(value) {
    if (value == null) return "";
    if (!["string", "number", "boolean"].includes(typeof value)) throw new Error("Expected text");
    return String(value);
  }

  function el(tag, className = "", value) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (value != null) node.textContent = text(value);
    return node;
  }

  function svgNode(tag, attributes = {}, value) {
    const node = document.createElementNS(SVG, tag);
    for (const [name, attribute] of Object.entries(attributes)) node.setAttribute(name, String(attribute));
    if (value != null) node.textContent = text(value);
    return node;
  }

  function items(value) {
    if (!Array.isArray(value) || value.length > 100) throw new Error("Expected up to 100 items");
    return value;
  }

  function record(value) {
    if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Expected object");
    return value;
  }

  function number(value) {
    const match = typeof value === "string"
      ? /^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?/i.exec(value.trim())
      : null;
    const parsed = typeof value === "number" ? value : match ? Number(match[0]) : null;
    return Number.isFinite(parsed) && Math.abs(parsed) <= 1e100 ? parsed : null;
  }

  function tone(value) {
    return ["accent", "gold", "warn", "danger"].includes(value) ? value : "default";
  }

  function section(type, title) {
    const node = el("section", `ff-widget ff-${type}`);
    node.setAttribute("aria-label", text(title) || t(titles[type]));
    if (title) node.append(el("h3", "ff-title", title));
    return node;
  }

  function tags(parent, values) {
    if (!values) return;
    const row = el("div", "ff-tags");
    items(values).forEach(value => row.append(el("span", "ff-tag", value)));
    parent.append(row);
  }

  function properties(values) {
    const grid = el("dl", "ff-properties");
    const entries = Array.isArray(values)
      ? items(values).map(item => [record(item).label, item.value])
      : Object.entries(record(values));
    for (const [label, value] of entries) {
      const pair = el("div", "ff-property");
      pair.append(el("dt", "", label), el("dd", "", value == null ? "—" : value));
      grid.append(pair);
    }
    return grid;
  }

  function weatherKind(condition) {
    const value = text(condition).toLowerCase();
    if (/雷|thunder|storm/.test(value)) return "thunder";
    if (/雪|snow|sleet|冰雹|hail/.test(value)) return "snow";
    if (/毛毛雨|drizzle/.test(value)) return "drizzle";
    if (/雨|rain|shower/.test(value)) return "rain";
    if (/雾|霾|fog|mist|haze/.test(value)) return "fog";
    if (/阴|overcast/.test(value)) return "overcast";
    if (/云|cloud/.test(value)) return "cloudy";
    if (/晴|sun|clear/.test(value)) return "sunny";
    return "unknown";
  }

  function weatherIcon(condition) {
    const kind = weatherKind(condition);
    const icon = svgNode("svg", {viewBox: "0 0 64 64", class: `ff-weather-icon ff-sky-${kind}`, "aria-hidden": "true"});
    if (kind === "sunny" || kind === "cloudy") {
      const sun = svgNode("g", {class: "ff-sun"});
      sun.append(svgNode("circle", {cx: 27, cy: 25, r: 11}));
      sun.append(svgNode("path", {d: "M27 6v5m0 28v5M8 25h5m28 0h5M13.5 11.5l3.5 3.5m20 20 3.5 3.5M13.5 38.5 17 35m20-20 3.5-3.5"}));
      icon.append(sun);
    }
    if (kind !== "sunny") {
      icon.append(svgNode("path", {class: "ff-cloud", d: "M17 43a10 10 0 0 1-1-20 15 15 0 0 1 28-1 10.5 10.5 0 1 1 3 21Z"}));
    }
    const paths = {
      rain: "m22 49-3 7m14-7-3 7m14-7-3 7",
      drizzle: "m22 49-1 2m12-2-1 2m12-2-1 2",
      snow: "M24 48v10m-4-7 8 4m0-4-8 4m22-7v10m-4-7 8 4m0-4-8 4",
      thunder: "m34 42-8 11h8l-5 9 14-15h-9l4-5",
      fog: "M13 49h38M19 55h26",
    };
    if (paths[kind]) icon.append(svgNode("path", {class: "ff-weather-detail", d: paths[kind]}));
    return icon;
  }

  function temperature(value) {
    const parsed = number(value);
    return parsed == null ? "—" : `${parsed}°`;
  }

  function withUnit(value, unit) {
    const raw = text(value);
    if (!unit || !raw || new RegExp(unit.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i").test(raw)) return raw;
    return `${raw}${unit}`;
  }

  function weather(data) {
    const currentData = data.current && typeof data.current === "object" && !Array.isArray(data.current) ? data.current : {};
    const node = section("weather", "");
    const forecast = items(data.forecast || []);
    forecast.forEach(record);
    const conditionValue = currentData.condition ?? currentData.weather ?? data.condition;
    const temperatureValue = currentData.temperature ?? currentData.temp ?? data.temperature;
    const feelsLike = currentData.feels_like ?? currentData.apparent ?? data.feels_like;
    const wind = currentData.wind ?? currentData.wind_speed ?? data.wind;
    const humidity = currentData.humidity ?? data.humidity;
    const high = currentData.high ?? data.high ?? forecast[0]?.high;
    const low = currentData.low ?? data.low ?? forecast[0]?.low;
    const hero = el("div", `ff-weather-hero ff-sky-${weatherKind(conditionValue)}`);
    const heading = el("div", "ff-weather-heading");
    heading.append(el("h3", "ff-title", data.location || t("天气")));
    if (data.updated || data.source) heading.append(el("div", "ff-caption", [text(data.updated), text(data.source)].filter(Boolean).join(" · ")));
    const current = el("div", "ff-weather-current");
    const degrees = el("div", "ff-temperature", temperature(temperatureValue));
    degrees.append(el("span", "ff-temperature-unit", "C"));
    const summary = el("div", "ff-weather-summary");
    summary.append(el("div", "ff-weather-condition", conditionValue || t("天气状况待确认")));
    summary.append(el("div", "ff-caption", t("最低 {low} / 最高 {high}", {low: temperature(low), high: temperature(high)})));
    current.append(degrees, summary, weatherIcon(conditionValue));
    const live = el("div", "ff-weather-live");
    for (const [key, label, unit] of [
      ["feels_like", t("体感"), "°C"], ["wind", t("风速"), " km/h"], ["humidity", t("湿度"), "%"], ["air_quality", t("空气质量"), ""],
    ]) {
      const value = {feels_like: feelsLike, wind, humidity, air_quality: data.air_quality}[key];
      if (value != null) {
        const chip = el("span", "ff-weather-chip");
        chip.append(el("span", "ff-caption", label), el("strong", "", withUnit(value, unit)));
        live.append(chip);
      }
    }
    hero.append(heading, current);
    if (live.childElementCount) hero.append(live);
    node.append(hero);
    if (forecast.length) {
      const list = el("div", "ff-forecast");
      const days = forecast.map(day => ({
        ...day,
        date: day.date ?? day.day ?? day.label,
        condition: day.condition ?? day.weather,
        low: day.low,
        high: day.high,
        precipitation: day.precipitation ?? day.rain ?? day.precip,
      }));
      const temperatures = days.flatMap(day => [number(day.low), number(day.high)]).filter(value => value != null);
      const min = Math.min(...temperatures);
      const max = Math.max(...temperatures);
      for (const day of days) {
        const row = el("div", "ff-forecast-row");
        row.append(el("span", "ff-forecast-date", day.date));
        const condition = el("span", "ff-forecast-condition");
        condition.append(weatherIcon(day.condition), el("span", "", day.condition || t("待确认")));
        const rain = number(day.precipitation);
        const probability = el("span", `ff-precipitation${rain != null && rain >= 60 ? " ff-rain-high" : ""}`, rain == null ? "—" : `${rain}%`);
        probability.setAttribute("aria-label", rain == null ? t("降水概率未知") : t("降水概率 {probability}%", {probability: rain}));
        const track = el("span", "ff-temperature-track");
        const low = number(day.low), high = number(day.high);
        if (low != null && high != null && high >= low) {
          const bar = el("span", "ff-temperature-bar");
          bar.style.setProperty("--bar-start", `${max === min ? 0 : (low - min) / (max - min) * 100}%`);
          bar.style.setProperty("--bar-width", `${max === min ? 100 : (high - low) / (max - min) * 100}%`);
          track.append(bar);
        }
        row.append(condition, probability, el("span", "ff-temperature-low", temperature(day.low)), track, el("span", "ff-temperature-high", temperature(day.high)));
        list.append(row);
      }
      node.append(list);
    }
    if (data.advisory || data.tip) {
      const tip = el("div", "ff-weather-advisory");
      tip.append(statusIcon("tip"), el("span", "", data.advisory || data.tip));
      node.append(tip);
    }
    return node;
  }

  function metrics(data) {
    const node = section("metrics", data.title);
    const grid = el("div", "ff-metric-grid");
    for (const item of items(data.items)) {
      record(item);
      const card = el("div", `ff-metric ff-tone-${tone(item.color ?? item.tone)}`);
      card.append(el("div", "ff-caption", item.label));
      const value = el("div", "ff-metric-value", item.value == null ? "—" : item.value);
      if (item.unit) value.append(el("span", "ff-metric-unit", item.unit));
      card.append(value);
      const change = item.change ?? item.delta ?? item.note;
      if (change != null) card.append(el("span", "ff-change", change));
      grid.append(card);
    }
    node.append(grid);
    return node;
  }

  function statusIcon(kind) {
    const icon = svgNode("svg", {viewBox: "0 0 24 24", class: "ff-status-icon", "aria-hidden": "true"});
    const paths = {
      tip: "M9 18h6m-5 3h4M8 14a6 6 0 1 1 8 0l-1 2H9Z",
      warning: "m12 3 10 18H2Zm0 6v5m0 3h.01",
      caution: "M8 3h8l5 5v8l-5 5H8l-5-5V8Zm4 4v6m0 4h.01",
      important: "m12 2 10 10-10 10L2 12Zm0 5v6m0 4h.01",
      note: "M12 11v6m0-10h.01M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0",
    };
    icon.append(svgNode("path", {d: paths[kind] || paths.note}));
    return icon;
  }

  function callout(data) {
    const labels = {note: "说明", tip: "建议", important: "重要", warning: "提醒", caution: "警告"}; // i18n: keep (catalog key; translated at use site)
    const aliases = {warn: "warning", info: "note", danger: "caution"};
    const requested = data.variant ?? data.tone ?? data.level;
    const kind = aliases[requested] || (Object.hasOwn(labels, requested) ? requested : "note");
    const node = section("callout", "");
    node.classList.add(`ff-callout-${kind}`);
    const header = el("div", "ff-callout-heading");
    header.append(statusIcon(kind), el("h3", "ff-title", data.title || t(labels[kind])));
    node.append(header);
    if (data.contentNode) node.append(data.contentNode);
    else if (data.body) node.append(el("p", "ff-body", data.body));
    if (data.items) {
      const list = el("ul", "ff-callout-list");
      items(data.items).forEach(value => list.append(el("li", "", value)));
      node.append(list);
    }
    return node;
  }

  function cards(data) {
    const node = section("cards", data.title);
    const grid = el("div", "ff-card-grid");
    for (const item of items(data.items)) {
      record(item);
      const card = el("article", "ff-info-card");
      const header = el("div", "ff-card-heading");
      header.append(el("h4", "ff-title", item.title));
      if (item.badge) header.append(el("span", "ff-badge", item.badge));
      card.append(header);
      if (item.subtitle) card.append(el("div", "ff-caption", item.subtitle));
      const description = item.description ?? item.body ?? item.summary;
      if (description) card.append(el("p", "ff-body", description));
      if (item.meta) card.append(properties(item.meta));
      tags(card, item.tags);
      grid.append(card);
    }
    node.append(grid);
    return node;
  }

  function timeline(data) {
    const node = section("timeline", data.title);
    const list = el("ol", "ff-timeline-list");
    for (const item of items(data.items)) {
      record(item);
      const status = ["done", "active", "warn"].includes(item.status) ? item.status : "upcoming";
      const row = el("li", `ff-timeline-item ff-state-${status}`);
      row.setAttribute("aria-label", t({done: "已完成", active: "进行中", warn: "需注意", upcoming: "待开始"}[status])); // i18n: keep (catalog keys)
      const time = item.time ?? item.step ?? item.date;
      if (time) row.append(el("span", "ff-step", time));
      row.append(el("h4", "ff-title", item.title));
      const detail = item.detail ?? item.description ?? item.body;
      if (detail) row.append(el("p", "ff-body", detail));
      list.append(row);
    }
    node.append(list);
    return node;
  }

  function checklist(data) {
    const node = section("checklist", data.title || t(titles.checklist));
    const count = el("div", "ff-check-count");
    count.setAttribute("aria-live", "polite");
    const progress = el("div", "ff-progress");
    progress.setAttribute("role", "progressbar");
    progress.setAttribute("aria-label", t("清单完成进度"));
    progress.setAttribute("aria-valuemin", "0");
    progress.setAttribute("aria-valuemax", "100");
    progress.append(el("span", "ff-progress-fill"));
    const list = el("div", "ff-check-list");
    const inputs = [];
    function update() {
      const done = inputs.filter(input => input.checked).length;
      count.textContent = `${done} / ${inputs.length}`;
      const percent = inputs.length ? done / inputs.length * 100 : 0;
      progress.style.setProperty("--bar-width", `${percent}%`);
      progress.setAttribute("aria-valuenow", String(percent));
    }
    for (const item of items(data.items)) {
      const value = typeof item === "string" ? {label: item} : record(item);
      const labelText = value.label ?? value.text ?? value.title;
      const detail = value.detail ?? value.note;
      const label = el("label", "ff-check-item");
      const input = el("input");
      input.type = "checkbox";
      input.checked = value.checked === true || value.done === true;
      input.addEventListener("change", update);
      inputs.push(input);
      const copy = el("span", "ff-check-copy");
      copy.append(el("span", "", labelText));
      if (detail) copy.append(el("span", "ff-caption", detail));
      label.append(input, copy);
      list.append(label);
    }
    update();
    node.append(count, progress, list);
    return node;
  }

  function chart(data) {
    const variant = data.variant || data.chart_type || (["bar", "line"].includes(data.type) ? data.type : "bar");
    if (!["bar", "line"].includes(variant)) throw new Error("Unknown chart variant");
    const node = section("chart", data.title);
    const points = items(data.items).map(point => {
      const value = record(point);
      const parsed = number(value.value);
      if (parsed == null) throw new Error("Expected finite chart values");
      return {...value, value: parsed};
    });
    if (!points.length) throw new Error("Expected finite chart values");
    const values = points.map(point => point.value);
    const min = Math.min(0, ...values), max = Math.max(0, ...values), range = max - min || 1;
    const valueLabel = point => `${point.value}${text(data.unit)}`;
    if (variant === "bar") {
      const list = el("div", "ff-bar-chart");
      for (const point of points) {
        const row = el("div", "ff-bar-row");
        row.append(el("span", "ff-bar-label", point.label), el("strong", "ff-bar-value", valueLabel(point)));
        const track = el("div", "ff-bar-track");
        track.style.setProperty("--zero", `${-min / range * 100}%`);
        const fill = el("span", `ff-bar-fill ff-tone-${tone(point.color ?? point.tone)}`);
        fill.style.setProperty("--bar-start", `${(Math.min(0, point.value) - min) / range * 100}%`);
        fill.style.setProperty("--bar-width", `${Math.abs(point.value) / range * 100}%`);
        track.append(fill);
        row.append(track);
        list.append(row);
      }
      node.append(list);
    } else {
      const width = Math.max(480, points.length * 72);
      const plot = svgNode("svg", {viewBox: `0 0 ${width} 240`, class: "ff-line-chart", role: "img"});
      plot.append(svgNode("title", {}, data.title || t(titles.chart)));
      plot.append(svgNode("desc", {}, points.map(point => `${text(point.label)}: ${valueLabel(point)}`).join("；")));
      const gradientId = `ff-chart-gradient-${++sequence}`;
      const defs = svgNode("defs");
      const gradient = svgNode("linearGradient", {id: gradientId, x1: "0", y1: "0", x2: "0", y2: "1"});
      gradient.append(svgNode("stop", {offset: "0%", class: "ff-area-top"}), svgNode("stop", {offset: "100%", class: "ff-area-bottom"}));
      defs.append(gradient);
      plot.append(defs);
      for (let i = 0; i <= 4; i++) {
        const y = 28 + i * 40;
        plot.append(svgNode("line", {x1: 40, y1: y, x2: width - 40, y2: y, class: "ff-chart-grid"}));
      }
      const coords = points.map((point, index) => [
        points.length === 1 ? width / 2 : 40 + index * (width - 80) / (points.length - 1),
        188 - (point.value - min) / range * 160,
      ]);
      const path = coords.map(([x, y], index) => `${index ? "L" : "M"}${x},${y}`).join(" ");
      const baseline = 188 - (0 - min) / range * 160;
      plot.append(svgNode("path", {d: `${path} L${coords.at(-1)[0]},${baseline} L${coords[0][0]},${baseline} Z`, class: "ff-chart-area", fill: `url(#${gradientId})`}));
      plot.append(svgNode("path", {d: path, class: "ff-chart-line"}));
      coords.forEach(([x, y], index) => {
        plot.append(svgNode("circle", {cx: x, cy: y, r: 4, class: "ff-chart-dot"}));
        plot.append(svgNode("text", {x, y: y - 12, class: "ff-chart-number"}, valueLabel(points[index])));
        const label = svgNode("text", {x, y: 224, class: "ff-chart-label"}, text(points[index].label).slice(0, 12));
        label.append(svgNode("title", {}, points[index].label));
        plot.append(label);
      });
      const scroll = el("div", "ff-chart-scroll");
      plot.style.setProperty("--chart-width", `${width}px`);
      scroll.append(plot);
      node.append(scroll);
    }
    return node;
  }

  function kv(data) {
    const node = section("kv", data.title);
    node.append(properties(data.items));
    tags(node, data.tags);
    return node;
  }

  function tabs(data, depth) {
    const node = section("tabs", data.title);
    const list = el("div", "ff-tab-list");
    list.setAttribute("role", "tablist");
    list.setAttribute("aria-label", text(data.title) || t(titles.tabs));
    const panels = [], buttons = [];
    const entries = items(data.items ?? data.tabs).map(item => {
      record(item);
      return {
        ...item,
        content: item.content ?? item.body ?? item.description ?? item.items,
      };
    });
    if (!entries.length) throw new Error("Expected tabs");
    const id = `ff-tabs-${++sequence}`;
    function select(index, focus = false) {
      buttons.forEach((button, i) => {
        button.setAttribute("aria-selected", String(i === index));
        button.tabIndex = i === index ? 0 : -1;
        panels[i].hidden = i !== index;
      });
      if (focus) buttons[index].focus();
    }
    entries.forEach((item, index) => {
      const button = el("button", "ff-tab", item.label);
      button.type = "button";
      button.id = `${id}-tab-${index}`;
      button.setAttribute("role", "tab");
      button.setAttribute("aria-controls", `${id}-panel-${index}`);
      const panel = el("div", "ff-tab-panel");
      panel.id = `${id}-panel-${index}`;
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", button.id);
      panel.tabIndex = 0;
      if (typeof item.content === "string") panel.append(el("p", "ff-body", item.content));
      else if (Array.isArray(item.content) && item.content.every(value => ["string", "number", "boolean"].includes(typeof value))) {
        const list = el("ul", "ff-callout-list");
        items(item.content).forEach(value => list.append(el("li", "", value)));
        panel.append(list);
      } else if (item.content != null) {
        const content = Array.isArray(item.content) ? items(item.content) : [item.content];
        content.forEach(child => panel.append(component(child, depth + 1)));
      }
      button.addEventListener("click", () => select(index));
      button.addEventListener("keydown", event => {
        const target = {ArrowRight: (index + 1) % entries.length, ArrowLeft: (index - 1 + entries.length) % entries.length, Home: 0, End: entries.length - 1}[event.key];
        if (target != null) {
          event.preventDefault();
          select(target, true);
        }
      });
      buttons.push(button);
      panels.push(panel);
      list.append(button);
    });
    select(0);
    node.append(list, ...panels);
    return node;
  }

  const renderers = {weather, metrics, callout, cards, timeline, checklist, chart, kv, tabs};
  function component(data, depth = 0) {
    record(data);
    const aliases = {stats: "metrics", kpi: "metrics", steps: "timeline", bar: "chart", line: "chart"};
    const type = aliases[data.type] || data.type;
    if (depth > 6 || !Object.hasOwn(renderers, type)) throw new Error("Unknown widget");
    return renderers[type]({
      ...data,
      type,
      ...(type === "chart" && ["bar", "line"].includes(data.type) && !data.variant
        ? {variant: data.type}
        : {}),
    }, depth);
  }

  function parse(raw) {
    // Only remove trailing commas outside JSON strings; quoted text must remain byte-for-byte intact.
    let clean = "", quoted = false, escaped = false;
    for (let i = 0; i < raw.length; i++) {
      const char = raw[i];
      if (quoted) {
        clean += char;
        if (escaped) escaped = false;
        else if (char === "\\") escaped = true;
        else if (char === '"') quoted = false;
      } else {
        if (char === '"') quoted = true;
        if (char === ",") {
          let next = i + 1;
          while (/\s/.test(raw[next] || "") && next < raw.length) next++;
          if (raw[next] === "}" || raw[next] === "]") continue;
        }
        clean += char;
      }
    }
    return JSON.parse(clean);
  }

  function renderBlock(raw) {
    try {
      if (typeof raw !== "string" || raw.length > 200000) return null;
      const data = parse(raw);
      const entries = Array.isArray(data) ? items(data) : [data];
      if (!entries.length) return null;
      const block = el("div", "ff-ui-block");
      block.dataset.uiSource = raw;
      entries.forEach(value => block.append(component(value)));
      return block;
    } catch (_) {
      return null;
    }
  }

  function renderStreamingPlaceholder(raw) {
    const type = /"type"\s*:\s*"([^"]+)"/.exec(raw)?.[1];
    const label = Object.hasOwn(titles, type) ? t(titles[type]) : t("信息");
    const node = el("div", "ff-widget ff-loading");
    node.setAttribute("role", "status");
    node.setAttribute("aria-busy", "true");
    node.append(statusIcon("note"), el("span", "", type === "weather"
      ? t("正在绘制{label}卡片…", {label})
      : t("正在排版{label}卡片…", {label})));
    return node;
  }

  window.fireflyUI = Object.assign(window.fireflyUI || {}, {renderBlock, renderStreamingPlaceholder, renderCallout: callout});
})();
