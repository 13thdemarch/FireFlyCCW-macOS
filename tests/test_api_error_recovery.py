"""Regression tests for malformed tool-call recovery and Windows shell output."""

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from openai import APIError

from fireflyccw.coding.shell import _decode_shell_output, run_shell_process
from fireflyccw.conversation.window import RequestWorker
from fireflyccw.runtime import PROMPTS
from fireflyccw.settings import connection_error, is_tool_call_json_error


TOOL_JSON_ERROR = "工具调用参数不是有效 JSON"
TOOL_ERROR_MESSAGE = "模型生成的工具调用参数不是有效 JSON，本轮已中断。请点击重试，或简化单次请求内容。"


def api_error(message, *, body=None, status=None):
    error = APIError(message, httpx.Request("POST", "https://example.invalid/v1"), body=body)
    error.status_code = status
    return error


class ErrorClassificationTests(unittest.TestCase):
    def test_stream_tool_json_error_has_specific_message_without_network_advice(self):
        error = api_error(TOOL_JSON_ERROR)
        self.assertTrue(is_tool_call_json_error(error))
        message = connection_error(error)
        self.assertIn(TOOL_JSON_ERROR, message)
        self.assertNotIn("请检查网络和接口配置", message)

    def test_http_400_tool_json_error_is_classified_from_response_body(self):
        error = api_error(
            "Bad Request",
            body={"error": {"message": "Failed to parse tool call arguments as valid JSON"}},
            status=400,
        )
        self.assertTrue(is_tool_call_json_error(error))
        self.assertEqual(connection_error(error), TOOL_ERROR_MESSAGE)

    def test_generic_stream_error_maps_to_safe_connection_category(self):
        message = connection_error(api_error("upstream stream reset by peer"))
        self.assertIn("APIError", message)
        self.assertIn("连接中断", message)
        self.assertNotIn("upstream stream reset by peer", message)

    def test_secrets_urls_and_html_are_not_echoed(self):
        error = api_error("auth failed Bearer secret123 sk-abc12345 api_key=mykey https://internal.local/v1")
        message = connection_error(error)
        for secret in ("secret123", "sk-abc12345", "mykey", "https://internal.local/v1"):
            self.assertNotIn(secret, message)

        html = connection_error(api_error("<html><body>502 Bad Gateway</body></html>"))
        self.assertNotIn("<html>", html)
        self.assertNotIn("502 Bad Gateway", html)
        self.assertIn("APIError", html)

    def test_provider_error_text_is_never_echoed(self):
        for error in (
            RuntimeError("PRIVATE-PROVIDER-ERROR sk-never-display"),
            api_error("PRIVATE-PROMPT hidden provider body"),
        ):
            message = connection_error(error)
            self.assertNotIn("PRIVATE", message)
            self.assertNotIn("sk-never-display", message)
            self.assertNotIn("hidden provider body", message)

    def test_existing_http_status_messages_remain_intact(self):
        expected = {
            401: "认证失败（HTTP 401），请检查密钥和模型权限。",
            429: "接口限流或额度不足（HTTP 429），请稍后重试或检查账户额度。",
            404: "接口或模型不存在（HTTP 404），请检查基础地址与模型 ID。",
        }
        for status, text in expected.items():
            with self.subTest(status=status):
                self.assertEqual(connection_error(api_error("provider failure", status=status)), text)
        not_found = api_error("unknown model", body={"error": {"message": "model_not_found"}}, status=400)
        self.assertIn("不存在或未启用", connection_error(not_found, model="test-model", mode="chat"))

    def test_timeout_errors_distinguish_connect_and_read(self):
        self.assertEqual(
            connection_error(httpx.ConnectTimeout("connect timed out")),
            "连接超时，请检查地址与网络后重试。",
        )
        read_msg = connection_error(httpx.ReadTimeout("read timed out"))
        self.assertIn("等待模型响应超时", read_msg)
        self.assertNotIn("请检查地址与网络", read_msg)

    def test_http_405_diagnostics_and_redirect_detection(self):
        plain = connection_error(api_error("Method Not Allowed", status=405))
        self.assertIn("HTTP 405", plain)
        self.assertIn("接口协议", plain)
        self.assertIn("/v1", plain)

        post_req = httpx.Request("POST", "http://api.example.com/v1/chat/completions")
        get_req = httpx.Request("GET", "https://api.example.com/v1/chat/completions")
        redir_resp = httpx.Response(301, request=post_req, headers={"Location": str(get_req.url)})
        final_resp = httpx.Response(405, request=get_req, history=[redir_resp])
        err_https = api_error("Method Not Allowed", status=405)
        err_https.response = final_resp
        msg_https = connection_error(err_https)
        self.assertIn("HTTP 405", msg_https)
        self.assertIn("http://", msg_https)
        self.assertIn("https://", msg_https)

        other_req = httpx.Request("GET", "https://other.example.net/v1/chat/completions")
        other_resp = httpx.Response(405, request=other_req, history=[redir_resp])
        err_other = api_error("Method Not Allowed", status=405)
        err_other.response = other_resp
        msg_other = connection_error(err_other)
        self.assertIn("HTTP 405", msg_other)
        self.assertIn("地址跳转把 POST 转成了 GET", msg_other)

    def test_settings_worker_auto_recovers_http_405_redirect_and_missing_v1(self):
        import asyncio
        import json
        from fireflyccw.settings import SettingsWorker, configuration

        with self.assertRaises(ValueError):
            configuration(json.dumps({
                "provider": "openai",
                "base_url": "https://api.example.com/V1/CHAT/COMPLETIONS",
                "api_key": "sk-test",
                "model": "gpt-4o",
                "system_role": "system",
            }), {})
        with self.assertRaises(ValueError):
            configuration(json.dumps({
                "provider": "openai",
                "base_url": "https://api.example.com/v1/images/generations",
                "api_key": "sk-test",
                "model": "gpt-image-1",
                "system_role": "system",
            }), {})

        # 1. Same-host http -> https 301 POST->GET redirect auto-upgrades and succeeds
        seen_urls = []
        post_req = httpx.Request("POST", "http://api.example.com/v1/chat/completions")
        get_req = httpx.Request("GET", "https://api.example.com/v1/chat/completions")
        redir = httpx.Response(301, request=post_req, headers={"Location": str(get_req.url)})
        resp_405 = httpx.Response(405, request=get_req, history=[redir])

        class _FakeModel:
            def __init__(self, base_url):
                self.base_url = base_url

            async def ainvoke(self, _messages):
                seen_urls.append(self.base_url)
                if self.base_url.startswith("http://"):
                    err = api_error("Method Not Allowed", status=405)
                    err.response = resp_405
                    raise err
                return AIMessage(content="连接成功")

        values = {
            "FIREFLY_PROVIDER": "openai",
            "FIREFLY_MODEL": "gpt-4o",
            "OPENAI_BASE_URL": "http://api.example.com/v1",
            "OPENAI_API_KEY": "sk-test",
            "FIREFLY_OPENAI_SYSTEM_ROLE": "system",
        }
        worker = SettingsWorker("test", values, None)
        with patch("fireflyccw.settings.make_model", side_effect=lambda _m, *, settings, **_: _FakeModel(settings["OPENAI_BASE_URL"])):
            asyncio.run(worker.perform())
        self.assertTrue(worker.result["ok"])
        self.assertEqual(worker.result["suggested_base_url"], "https://api.example.com/v1")
        self.assertEqual(seen_urls, ["http://api.example.com/v1", "https://api.example.com/v1"])

        # 2. Cross-host redirect MUST NOT auto-retry (protects API key)
        seen_cross = []
        cross_req = httpx.Request("GET", "https://evil.example.net/v1/chat/completions")
        cross_resp = httpx.Response(405, request=cross_req, history=[redir])

        class _CrossModel:
            def __init__(self, base_url):
                self.base_url = base_url

            async def ainvoke(self, _messages):
                seen_cross.append(self.base_url)
                err = api_error("Method Not Allowed", status=405)
                err.response = cross_resp
                raise err

        worker_cross = SettingsWorker("test", values, None)
        with patch("fireflyccw.settings.make_model", side_effect=lambda _m, *, settings, **_: _CrossModel(settings["OPENAI_BASE_URL"])):
            asyncio.run(worker_cross.perform())
        self.assertFalse(worker_cross.result["ok"])
        self.assertEqual(seen_cross, ["http://api.example.com/v1"])
        self.assertIn("HTTP 405", worker_cross.result["message"])

        # 3. OpenAI subpath missing /v1 auto-retries with /v1 on 405
        seen_v1 = []

        class _SubpathModel:
            def __init__(self, base_url):
                self.base_url = base_url

            async def ainvoke(self, _messages):
                seen_v1.append(self.base_url)
                if not self.base_url.endswith("/v1"):
                    raise api_error("Method Not Allowed", status=405)
                return AIMessage(content="连接成功")

        subpath_values = {**values, "OPENAI_BASE_URL": "https://relay.example.com/openai"}
        worker_v1 = SettingsWorker("test", subpath_values, None)
        with patch("fireflyccw.settings.make_model", side_effect=lambda _m, *, settings, **_: _SubpathModel(settings["OPENAI_BASE_URL"])):
            asyncio.run(worker_v1.perform())
        self.assertTrue(worker_v1.result["ok"])
        self.assertEqual(worker_v1.result["suggested_base_url"], "https://relay.example.com/openai/v1")
        self.assertEqual(seen_v1, ["https://relay.example.com/openai", "https://relay.example.com/openai/v1"])


class _FakeAgent:
    def __init__(self, streams):
        self.streams = streams
        self.inputs = []

    def stream(self, stream_input, config, stream_mode):
        self.inputs.append(stream_input)
        for event in self.streams.pop(0):
            if isinstance(event, BaseException):
                raise event
            yield event

    def get_state(self, config):
        return SimpleNamespace(next=(), interrupts=())


@contextmanager
def _agent_context(agent):
    yield agent, {"configurable": {"thread_id": "test"}}


def run_request(streams):
    agent = _FakeAgent(streams)
    worker = RequestWorker(
        {"id": "conversation", "mode": "chat"}, "原始输入", object(), Path.cwd(), None,
        message_id=1, attachments=[],
    )
    worker.cancel_event.wait = lambda timeout: False
    with patch("fireflyccw.conversation.window.open_agent", return_value=_agent_context(agent)):
        result = worker._request(None)
    return result, agent


class RequestWorkerRecoveryTests(unittest.TestCase):
    def test_mid_stream_retry_resumes_checkpoint_without_replaying_input(self):
        tool_update = {"model": {"messages": [AIMessage(id="turn-1", content="", tool_calls=[{
            "name": "search", "args": {}, "id": "call-1", "type": "tool_call",
        }])]}}
        final_update = {"model": {"messages": [AIMessage(id="turn-2", content="分析完成")]}}
        result, agent = run_request([
            [("updates", tool_update), api_error(TOOL_JSON_ERROR)],
            [("updates", final_update)],
        ])
        self.assertEqual(result, ("分析完成", ""))
        self.assertIsNone(agent.inputs[1])

    def test_first_step_retry_replays_original_human_message(self):
        result, agent = run_request([
            [api_error(TOOL_JSON_ERROR)],
            [("updates", {"model": {"messages": [AIMessage(content="恢复成功")]}})],
        ])
        self.assertEqual(result, ("恢复成功", ""))
        self.assertIsInstance(agent.inputs[0]["messages"][0], HumanMessage)
        self.assertIs(agent.inputs[1], agent.inputs[0])

    def test_malformed_tool_json_retry_exhaustion_stops_after_three_attempts(self):
        result, agent = run_request([[api_error(TOOL_JSON_ERROR)]] * 3)
        self.assertEqual(len(agent.inputs), 3)
        self.assertEqual(result, ("", TOOL_ERROR_MESSAGE))

    def test_generic_api_error_is_not_retried(self):
        result, agent = run_request([[api_error("socket closed")]])
        self.assertEqual(len(agent.inputs), 1)
        self.assertIn("APIError", result[1])
        self.assertIn("连接中断", result[1])
        self.assertNotIn("socket closed", result[1])


class ShellOutputTests(unittest.TestCase):
    def test_utf8_chinese_decodes_cleanly(self):
        self.assertEqual(_decode_shell_output("错误：文件不存在".encode("utf-8")), "错误：文件不存在")

    def test_gb18030_powershell_error_decodes_cleanly_on_windows(self):
        raw = "所在位置 行:1 字符:118\r\n重定向运算符“<”保留供将来使用".encode("gb18030")
        with patch("fireflyccw.coding.shell.os.name", "nt"):
            decoded = _decode_shell_output(raw)
        self.assertNotIn("\ufffd", decoded)
        self.assertIn("重定向运算符", decoded)

    def test_mixed_utf8_and_gb18030_lines_decode_cleanly(self):
        raw = "UTF-8：错误\n".encode("utf-8") + "PowerShell：重定向运算符“<”\n".encode("gb18030")
        with patch("fireflyccw.coding.shell.os.name", "nt"):
            decoded = _decode_shell_output(raw)
        self.assertNotIn("\ufffd", decoded)
        self.assertIn("UTF-8：错误", decoded)
        self.assertIn("PowerShell：重定向运算符", decoded)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell test")
    def test_real_powershell_heredoc_failure_has_no_mojibake(self):
        with TemporaryDirectory() as directory:
            result = run_shell_process(
                "python3 - <<'EOF'\nprint(1)\nEOF",
                workspace_root=Path(directory),
                cwd="",
            )
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("\ufffd", result["output"])


class PromptAndCssRegressionTests(unittest.TestCase):
    def test_code_prompt_mentions_powershell_and_direct_attachment_analysis(self):
        if os.name == "nt":
            self.assertIn("PowerShell", PROMPTS["code"])
        else:
            self.assertIn("POSIX shell", PROMPTS["code"])
        self.assertIn("附件", PROMPTS["code"])

    def test_error_message_css_has_no_left_border(self):
        css = (Path(__file__).parents[1] / "src/fireflyccw/conversation/web/style.css").read_text(encoding="utf-8")
        start = css.index(".message.error {")
        end = css.index("}", start)
        self.assertNotIn("border-left: 3px", css[start:end])


if __name__ == "__main__":
    unittest.main()
