import json
import subprocess
import textwrap
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.smoke import OfflineModel


ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/fireflyccw/conversation/web/ui-widgets.js"
MARKDOWN = ROOT / "src/fireflyccw/conversation/web/markdown.js"


class ReplyUIWidgetTests(unittest.TestCase):
    def test_widgets_streaming_security_and_markdown_integration(self):
        script = textwrap.dedent(
            r"""
            import fs from "node:fs";
            import path from "node:path";
            import vm from "node:vm";

            class Node {
              constructor(tag = "#node") {
                this.nodeType = tag === "#fragment" ? 11 : 1;
                this.tagName = tag.toUpperCase();
                this.children = [];
                this.childNodes = [];
                this.attributes = {};
                this.dataset = {};
                this.style = {setProperty: (name, value) => { this.style[name] = String(value); }};
                this.hidden = false;
                this.checked = false;
                this.listeners = {};
                this.classList = {
                  values: new Set(),
                  add: (...names) => names.forEach(name => this.classList.values.add(name)),
                  contains: name => this.classList.values.has(name),
                };
                Object.defineProperty(this, "className", {
                  set: value => {
                    this.classList.values.clear();
                    String(value || "").split(/\s+/).filter(Boolean).forEach(name => this.classList.values.add(name));
                  },
                  get: () => [...this.classList.values].join(" "),
                });
              }
              append(...items) {
                for (const item of items) {
                  if (item == null) continue;
                  this.childNodes.push(item);
                  if (item.nodeType === 1 || item.nodeType === 11) this.children.push(item);
                }
              }
              replaceChildren(...items) { this.children = []; this.childNodes = []; this.append(...items); }
              set textContent(value) { this.childNodes = [{nodeType: 3, textContent: String(value)}]; this.children = []; }
              get textContent() { return this.childNodes.map(node => node.textContent || "").join(""); }
              setAttribute(name, value) {
                this.attributes[name] = String(value);
                if (name === "class") this.className = value;
              }
              getAttribute(name) { return this.attributes[name]; }
              addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
              dispatchEvent(event) { for (const callback of this.listeners[event.type] || []) callback(event); }
              focus() {}
              walk() { return [this, ...this.children.flatMap(child => child.walk())]; }
              matches(selector) {
                const tag = selector.match(/^[a-z0-9-]+/i)?.[0];
                const classes = [...selector.matchAll(/\.([a-z0-9_-]+)/gi)].map(match => match[1]);
                return (!tag || this.tagName.toLowerCase() === tag.toLowerCase()) &&
                  classes.every(name => this.classList.contains(name));
              }
              querySelectorAll(selector) { return this.walk().filter(node => node.nodeType === 1 && node.matches(selector)); }
              querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
            }
            const document = {
              createElement: tag => new Node(tag),
              createElementNS: (_ns, tag) => new Node(tag),
              createTextNode: text => ({nodeType: 3, textContent: String(text)}),
              createDocumentFragment: () => new Node("#fragment"),
            };
            const window = {};
            const sandbox = {document, window, console};
            vm.runInNewContext(fs.readFileSync(path.join(path.dirname(process.argv[1]), "i18n.js"), "utf8"), sandbox);
            vm.runInNewContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);
            vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);

            const payload = [
              {type: "weather", location: "西安", current: {temp: "22°C", weather: "晴", apparent: "20°C", wind_speed: "8 km/h", humidity: "55%"}, forecast: [
                {day: "今天", weather: "晴", low: "12", high: "26", rain: "10%"},
                {day: "明天", weather: "小雨", low: "14", high: "21", rain: "80%"},
              ]},
              {type: "stats", items: [{label: "完成率", value: "86%", unit: "%", delta: "+4%", tone: "accent"}]},
              {type: "callout", tone: "warn", title: "提醒", body: "<script>alert(1)</script>", items: ["保持文本安全"]},
              {type: "cards", items: [{title: "方案 A", summary: "<img src=x onerror=alert(1)>", tags: ["轻量"]}]},
              {type: "steps", items: [{step: "09:00", title: "开始", status: "done", description: "准备"}]},
              {type: "checklist", items: [{text: "准备资料", done: false}, {title: "发送邮件"}]},
              {type: "chart", items: [{label: "A", value: "4"}, {label: "B", value: "2"}]},
              {type: "chart", chart_type: "line", items: [{label: "一月", value: "1"}, {label: "二月", value: "3"}]},
              {type: "kv", items: {作者: "流萤", 状态: "草稿"}, tags: ["研究"]},
              {type: "tabs", tabs: [{label: "概览", body: "第一面板"}, {label: "细节", items: ["第二面板"]}]},
            ];
            const block = window.fireflyUI.renderBlock(JSON.stringify(payload));
            if (!block || block.querySelectorAll(".ff-widget").length !== 10) throw new Error("all widgets rendered");
            if (block.querySelectorAll("script").length || block.querySelectorAll("img").length) throw new Error("unsafe element rendered");
            if (!block.textContent.includes("<script>alert(1)</script>")) throw new Error("text was not preserved safely");
            if (block.textContent.includes("20°C°C") || block.textContent.includes("8 km/h km/h") || block.textContent.includes("55%%")) throw new Error("weather units duplicated");
            if (!block.querySelector(".ff-bar-chart") || !block.querySelector(".ff-callout-warning")) throw new Error("field aliases");
            const lineAlias = window.fireflyUI.renderBlock(JSON.stringify({type: "line", items: [{label: "X", value: "12"}]}));
            if (!lineAlias || !lineAlias.querySelector(".ff-line-chart")) throw new Error("chart type alias");
            const checks = block.querySelectorAll("input");
            if (checks.length < 2) throw new Error("checklist inputs missing");
            checks[0].checked = true;
            checks[0].dispatchEvent({type: "change"});
            if (!block.querySelector(".ff-check-count").textContent.includes("1 / 2")) throw new Error("checklist count");
            const tabs = block.querySelectorAll(".ff-tab");
            tabs[1].dispatchEvent({type: "click"});
            if (block.querySelectorAll(".ff-tab-panel")[0].hidden !== true) throw new Error("tabs did not switch");
            if (block.querySelectorAll(".ff-tab-panel")[1].hidden !== false) throw new Error("active tab hidden");
            if (!window.fireflyUI.renderStreamingPlaceholder('{"type":"weather"').textContent.includes("天气")) throw new Error("stream placeholder");
            if (window.fireflyUI.renderBlock('{"type":"metrics"') !== null) throw new Error("malformed JSON did not fall back");
            const line = block.querySelector(".ff-line-chart");
            if (line.getAttribute("class") !== "ff-line-chart") throw new Error("line chart missing");
            if (line.querySelector(".ff-chart-area").className !== "ff-chart-area") throw new Error("area path missing");

            const root = new Node("div");
            window.fireflyMarkdown.render(root, '> [!TIP]\n> 记得 **备份**\n\n> 普通引用\n\n```firefly-ui\n{"type":"kv","items":{"x":"y"}}\n```');
            if (root.querySelectorAll(".ff-callout").length !== 1) throw new Error("alert callout");
            if (!root.querySelector(".ff-callout strong") || root.textContent.includes("**")) throw new Error("alert markdown");
            if (root.querySelectorAll(".md-quote").length !== 1) throw new Error("ordinary quote changed");
            if (root.querySelectorAll(".ff-kv").length !== 1) throw new Error("markdown widget");
            const loading = new Node("div");
            window.fireflyMarkdown.render(loading, '```firefly-ui\n{"type":"weather"');
            if (!loading.querySelector(".ff-loading")) throw new Error("streaming markdown placeholder");
            const fallback = new Node("div");
            window.fireflyMarkdown.render(fallback, '```firefly-ui\n{"type":"unknown"}\n```');
            if (!fallback.querySelector("pre")) throw new Error("unknown widget fallback");
            """
        )
        result = subprocess.run(
            ["node", "--input-type=module", "-e", script, str(UI), str(MARKDOWN)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_weather_response_keeps_text_and_structured_card(self):
        from unittest.mock import patch
        from fireflyccw.web_search import get_weather

        def response(payload):
            class Response:
                def __enter__(self): return self
                def __exit__(self, *args): pass
                def read(self, _limit): return __import__("json").dumps(payload).encode()
            return Response()

        geo = {"results": [{"name": "西安", "latitude": 34.3, "longitude": 108.9}]}
        forecast = {
            "current": {
                "time": "2026-12-05T10:00",
                "temperature_2m": 8,
                "apparent_temperature": 6,
                "weather_code": 0,
                "wind_speed_10m": 4,
            },
            "daily": {
                "time": ["2026-12-05", "2026-12-06"],
                "weather_code": [73],
                "temperature_2m_max": [14],
                "temperature_2m_min": [1],
                "precipitation_probability_max": [5],
            },
        }
        with patch("fireflyccw.web_search.urlopen", side_effect=[response(geo), response(forecast)]):
            result = get_weather.invoke({"location": "西安"})
        self.assertIn("Open-Meteo", result)
        self.assertIn("未来预报", result)
        self.assertIn("```firefly-ui", result)
        self.assertIn('"type": "weather"', result)
        self.assertIn('"temperature": 8', result)
        self.assertIn("中雪", result)


class WebEngineReplyUIWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.processEvents()

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-web-widgets-")
        self.root = Path(self.temporary.name)
        self.window = ConversationWindow(
            root=self.root,
            model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env",
            settings_environ={},
        )
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUI?.confirm && window.fireflyUI?.renderBlock)"))

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.shutdown()
            window.hide()
            window.close()
            window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.window = None
        self.temporary.cleanup()

    def until(self, predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Timed out waiting for WebEngine state")

    def js(self, code):
        loop, result = QEventLoop(), []
        self.window.view.page().runJavaScript(code, lambda value: (result.append(value), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertTrue(result, "WebEngine JavaScript callback timed out")
        return result[0]

    def test_real_webengine_reply_widgets(self):
        source = "\n".join([
            "天气和准备：",
            "```firefly-ui",
            json.dumps([
                {"type": "weather", "location": "西安", "temperature": 12, "condition": "晴",
                 "forecast": [{"date": "今天", "low": 8, "high": 16, "precipitation": 10}]},
                {"type": "checklist", "items": [{"label": "带伞"}, {"label": "带水"}]},
                {"type": "tabs", "items": [{"label": "概览", "content": "天气不错"},
                                             {"label": "细节", "content": "风速较低"}]},
                {"type": "chart", "variant": "line",
                 "items": [{"label": "今天", "value": 8}, {"label": "明天", "value": 12}]},
            ], ensure_ascii=False),
            "```",
            "",
            "> [!WARNING]",
            "> **请确认**后再出门。",
        ])
        script = json.dumps(source, ensure_ascii=False)
        self.js(f"""(() => {{
            const root = document.createElement("div");
            root.id = "reply-ui-test";
            document.body.append(root);
            window.fireflyMarkdown.render(root, {script});
        }})()""")
        self.assertTrue(self.js("Boolean(document.querySelector('#reply-ui-test .ff-callout strong'))"))
        self.assertFalse(self.js("document.querySelector('#reply-ui-test .ff-callout').textContent.includes('**')"))
        self.assertEqual(json.loads(self.js("""(() => {
            const area = document.querySelector("#reply-ui-test .ff-chart-area");
            const label = document.querySelector("#reply-ui-test .ff-chart-label");
            return JSON.stringify([getComputedStyle(area).stroke, getComputedStyle(label).stroke]);
        })()""")), ["none", "none"])
        self.assertEqual(self.js("""(() => {
            const input = document.querySelector("#reply-ui-test .ff-checklist input");
            input.click();
            return document.querySelector("#reply-ui-test .ff-check-count").textContent;
        })()"""), "1 / 2")
        self.assertTrue(self.js("""(() => {
            const tabs = document.querySelectorAll("#reply-ui-test .ff-tab");
            tabs[1].click();
            return document.querySelectorAll("#reply-ui-test .ff-tab-panel")[1].hidden === false &&
                document.querySelectorAll("#reply-ui-test .ff-tab-panel")[0].hidden === true;
        })()"""))
