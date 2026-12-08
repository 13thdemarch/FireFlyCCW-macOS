"""Privacy-gated memory helpers for the desktop companion."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import closing
from pathlib import Path

from fireflyccw.thinking import split_thinking

from .chat_network import ChatMemoryNetwork
from .extractors import parse_json_object
from .middleware import message_text

logger = logging.getLogger(__name__)

COMPANION_MEMORY_MODES = ("off", "replies_only", "replies_and_habits")
DEFAULT_COMPANION_MEMORY_MODE = "replies_and_habits"
COMPANION_CONVERSATION_ID = "desktop-companion"

# i18n: not-user-visible — prompt/tool-layer text.
_DEFAULT_PRIVACY_KEYWORDS = (
    "password", "1password", "bitwarden", "keepass", "lastpass", "keychain", "vault",
    "incognito", "inprivate", "private browsing", "无痕", "隐私窗口",
    "密码", "密钥", "支付", "支付宝", "微信支付", "银行", "网银", "收银台", "checkout",
    "wallet", "authenticator", "otp", "totp",
)

MEMORY_SENSITIVE_PROCESSES = frozenset({
    name
    for name in (
        "wechat.exe", "weixin.exe", "qq.exe", "tim.exe", "feishu.exe", "lark.exe",
        "dingtalk.exe", "telegram.exe", "whatsapp.exe", "discord.exe", "slack.exe",
        "outlook.exe", "thunderbird.exe", "foxmail.exe", "winword.exe", "excel.exe",
        "powerpnt.exe", "wps.exe", "et.exe", "wpp.exe", "acrord32.exe", "acrobat.exe",
        "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "mstsc.exe",
        "anydesk.exe", "teamviewer.exe", "todesk.exe", "sunloginclient.exe",
        "powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe",
    )
} | {
    name.removesuffix(".exe")
    for name in (
        "wechat.exe", "weixin.exe", "qq.exe", "tim.exe", "feishu.exe", "lark.exe",
        "dingtalk.exe", "telegram.exe", "whatsapp.exe", "discord.exe", "slack.exe",
        "outlook.exe", "thunderbird.exe", "foxmail.exe", "winword.exe", "excel.exe",
        "powerpnt.exe", "wps.exe", "et.exe", "wpp.exe", "acrord32.exe", "acrobat.exe",
        "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe", "mstsc.exe",
        "anydesk.exe", "teamviewer.exe", "todesk.exe", "sunloginclient.exe",
        "powershell.exe", "pwsh.exe", "cmd.exe", "windowsterminal.exe",
    )
})

# i18n: not-user-visible — prompt/tool-layer text.
MEMORY_SENSITIVE_KEYWORDS = tuple(dict.fromkeys(_DEFAULT_PRIVACY_KEYWORDS + (
    "微信", "企业微信", "钉钉", "飞书", "邮箱", "收件箱", "发件箱", "私信", "聊天记录",
    "请假", "简历", "合同", "工资", "薪酬", "社保", "医保", "医院", "病历", "体检",
    "门诊", "处方", "身份证", "护照", "驾驶证", "银行卡", "信用卡", "账单", "发票",
    "转账", "余额", "验证码", "登录", "注册", "证券", "券商", "税务", "政务", "保密",
    "机密", "内部资料", ".env", "secret", "token", "api_key", "apikey", "private key",
    "id_rsa", "mail.google", "outlook.live", "mail.qq", "mail.163", "webmail", "banking",
    "alipay", "wechatpay",
)))

# i18n: not-user-visible — prompt/tool-layer text.
COMPANION_REPLY_PROMPT = """只输出 JSON，格式为 {"nodes": [...], "edges": [...]}。
从这次桌面陪伴对话中提取稳定、低敏感度的用户习惯、偏好、兴趣、近期心情或计划。
只记录用户本人明确表达或合理概括的长期信息；禁止提取秘密、密码、令牌、个人证件、
联系方式、文件名或路径、第三方聊天内容、办公文档内容、屏幕上的一次性细节。
不要生成 supersedes。没有可靠增量就返回空列表。node_type 必须是
core_profile/relationship/entity/event/commitment/state，epistemic_type 必须是
explicit/inferred；edges 使用 source_label、target_label、relation。"""

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----", re.I)
_SECRET_TOKEN_RES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{8,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{8,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{12,}\b"),
    re.compile(r"\bBearer\s+\S+", re.I),
)
# i18n: not-user-visible — prompt/tool-layer text.
_CREDENTIAL_RE = re.compile(
    r"(?:password|passwd|secret|token|api_key|apikey|验证码|密码)\s*[:=：]\s*\S+",
    re.I,
)
_CHINESE_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])"
    r"(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_BANK_CARD_RE = re.compile(r"(?<!\d)\d(?:[ -]?\d){15,18}(?!\d)")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_LOCAL_PATH_RE = re.compile(r"(?:[A-Za-z]:\\[^\s]+|/(?:Users|home)/[^\s]+)")
_AUTH_URL_RE = re.compile(
    r"https?://[^\s]+[?&](?:token|key|api_key|auth|secret|sig|session|password)=",
    re.I,
)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
_FILE_RE = re.compile(
    r"(?<![\w])(?:[\w .()\\/-]+)\.(?:docx?|xlsx?|pptx?|pdf|env|pem|key)\b",
    re.I,
)


def _process_basename(process_name: str) -> str:
    return re.split(r"[\\/]", str(process_name or "").strip())[-1].casefold()


def _privacy_helpers():
    # Imported lazily because screen_companion imports this module from its worker path.
    try:
        from fireflyccw.screen_companion import (
            is_sensitive_window,
            parse_ignore_keywords,
        )
    except Exception:
        def parse_ignore_keywords(raw: str) -> tuple[str, ...]:
            if not isinstance(raw, str) or not raw.strip():
                return ()
            return tuple(item.strip().casefold() for item in re.split(r"[,，\n]+", raw) if item.strip())

        def is_sensitive_window(title: str, process_name: str = "", extra_keywords: str = "") -> bool:
            haystack = f"{title or ''} {process_name or ''}".casefold()
            return any(keyword and keyword.casefold() in haystack
                       for keyword in (*_DEFAULT_PRIVACY_KEYWORDS, *parse_ignore_keywords(extra_keywords)))

    return is_sensitive_window, parse_ignore_keywords


def is_memory_sensitive_context(
    title: str = "", process_name: str = "", extra_keywords: str = "", topic: str = "",
) -> bool:
    process = _process_basename(process_name)
    if process in MEMORY_SENSITIVE_PROCESSES:
        return True
    is_sensitive_window, parse_ignore_keywords = _privacy_helpers()
    if is_sensitive_window(title, process_name, extra_keywords):
        return True
    haystack = f"{title or ''} {process_name or ''} {topic or ''}".casefold()
    keywords = (*MEMORY_SENSITIVE_KEYWORDS, *parse_ignore_keywords(extra_keywords))
    return any(keyword and keyword.casefold() in haystack for keyword in keywords)


def contains_sensitive_text(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    if _PRIVATE_KEY_RE.search(text) or _CREDENTIAL_RE.search(text):
        return True
    if any(pattern.search(text) for pattern in _SECRET_TOKEN_RES):
        return True
    if any(pattern.search(text) for pattern in (
        _CHINESE_ID_RE, _MOBILE_RE, _BANK_CARD_RE, _EMAIL_RE, _LOCAL_PATH_RE, _AUTH_URL_RE,
    )):
        return True
    lowered = text.casefold()
    return any(keyword.casefold() in lowered for keyword in MEMORY_SENSITIVE_KEYWORDS)


def sanitize_topic_for_memory(topic: str, extra_keywords: str = "") -> str:
    if not isinstance(topic, str):
        return ""
    if not topic.strip() or contains_sensitive_text(topic):
        return ""
    if is_memory_sensitive_context(topic=topic, extra_keywords=extra_keywords):
        return ""
    value = _URL_RE.sub("", topic)
    value = _FILE_RE.sub("", value)
    value = re.sub(r"\s+", " ", value).strip()[:32].strip()
    if not value or contains_sensitive_text(value):
        return ""
    if is_memory_sensitive_context(topic=value, extra_keywords=extra_keywords):
        return ""
    return value


def _skip(reason: str, *, habits: bool = False) -> dict:
    result = {"skipped": True, "reason": reason, "nodes": 0}
    if not habits:
        result["edges"] = 0
    return result


def _model_json(model, payload: dict) -> dict:
    raw = model.invoke(COMPANION_REPLY_PROMPT + "\n" + json.dumps(payload, ensure_ascii=False))
    if isinstance(raw, str):
        text = raw
    else:
        try:
            text = message_text(raw)
        except Exception:
            text = str(raw)
    _, visible = split_thinking(text)
    return parse_json_object(visible) or parse_json_object(text) or {}


def _node_is_formal(network: ChatMemoryNetwork, node: dict) -> bool:
    if node["pinned"]:
        return True
    if node["epistemic_type"] != "explicit":
        return False
    rows = network.db.execute(
        "SELECT conversation_id FROM memory_sources WHERE target_kind='node' AND target_id=?",
        (node["id"],),
    ).fetchall()
    return not rows or any(row["conversation_id"] != COMPANION_CONVERSATION_ID for row in rows)


def _existing_node(network: ChatMemoryNetwork, node_type: str, label: str) -> dict | None:
    row = network.db.execute(
        "SELECT * FROM memory_nodes WHERE node_type=? AND label=? COLLATE NOCASE "
        "AND status IN ('active','dormant') ORDER BY id DESC LIMIT 1",
        (node_type, label),
    ).fetchone()
    if row is None:
        return None
    from .core import decode_row
    return decode_row(row)


def _is_suppressed(network: ChatMemoryNetwork, label: str) -> bool:
    return network.db.execute(
        "SELECT 1 FROM memory_suppressions WHERE label=? COLLATE NOCASE LIMIT 1",
        (label,),
    ).fetchone() is not None


# i18n: not-user-visible — prompt/tool-layer text.
def record_companion_reply_memory(
    data_root: Path,
    user_text: str,
    assistant_text: str,
    *,
    topic: str = "",
    window_title: str = "",
    process_name: str = "",
    extra_keywords: str = "",
    memory_mode: str = DEFAULT_COMPANION_MEMORY_MODE,
    model=None,
) -> dict:
    if memory_mode not in {"replies_only", "replies_and_habits"} or not str(user_text or "").strip():
        return _skip("disabled_or_empty")
    if is_memory_sensitive_context(window_title, process_name, extra_keywords, topic):
        return _skip("sensitive_context")
    if contains_sensitive_text(user_text) or contains_sensitive_text(assistant_text):
        return _skip("sensitive_text")
    if model is None:
        return {"skipped": False, "nodes": 0, "edges": 0}

    safe_topic = sanitize_topic_for_memory(topic, extra_keywords)
    payload = {
        "topic": safe_topic,
        "user": str(user_text).strip()[:500],
        "assistant": str(assistant_text).strip()[:500],
    }
    try:
        data = _model_json(model, payload)
    except Exception as error:
        logger.exception("Companion memory extraction failed")
        return {"ok": False, "error": str(error), "nodes": 0, "edges": 0}

    quote = f"[桌面陪伴]{f'({safe_topic}) ' if safe_topic else ''}{str(user_text).strip()[:160]}"
    counts = {"skipped": False, "nodes": 0, "edges": 0}
    labels: dict[str, int | None] = {}
    try:
        with closing(ChatMemoryNetwork(data_root)) as network:
            for item in data.get("nodes", []) if isinstance(data.get("nodes"), list) else []:
                if not isinstance(item, dict):
                    continue
                label = str(item.get("label") or "").strip()
                summary = str(item.get("summary") or "").strip()
                aliases = item.get("aliases")
                if not isinstance(aliases, list):
                    aliases = []
                text_to_check = " ".join([label, summary, *(str(alias) for alias in aliases)])
                if (
                    not label
                    or contains_sensitive_text(text_to_check)
                    or is_memory_sensitive_context(
                        topic=text_to_check, extra_keywords=extra_keywords
                    )
                ):
                    continue
                node_type = item.get("node_type")
                epistemic_type = item.get("epistemic_type", "inferred")
                if node_type not in {"core_profile", "relationship", "entity", "event", "commitment", "state"}:
                    continue
                if epistemic_type not in {"explicit", "inferred"}:
                    epistemic_type = "inferred"
                old = _existing_node(network, node_type, label)
                key = label.casefold()
                if old is None and _is_suppressed(network, label):
                    labels[key] = None
                    continue
                if old is not None and _node_is_formal(network, old):
                    labels[key] = old["id"]
                    continue
                node = network.upsert_node(
                    node_type,
                    label,
                    summary,
                    aliases=aliases,
                    epistemic_type=epistemic_type,
                    strength=(
                        None
                        if old is not None
                        else (0.42 if epistemic_type == "explicit" else 0.35)
                    ),
                    source="auto",
                    conversation_id=COMPANION_CONVERSATION_ID,
                    quote_excerpt=quote,
                )
                labels[key] = node["id"] if node and node["status"] in {"active", "dormant"} else None
                counts["nodes"] += int(node is not None)

            for item in data.get("edges", []) if isinstance(data.get("edges"), list) else []:
                if not isinstance(item, dict):
                    continue
                try:
                    source = labels.get(str(item["source_label"]).casefold())
                    target = labels.get(str(item["target_label"]).casefold())
                    relation = str(item["relation"]).strip()
                    if source is not None and target is not None and relation:
                        network.upsert_edge(
                            source,
                            target,
                            relation,
                            conversation_id=COMPANION_CONVERSATION_ID,
                            quote_excerpt=quote,
                        )
                        counts["edges"] += 1
                except Exception:
                    logger.exception("Invalid companion memory edge skipped")
            return counts
    except Exception as error:
        logger.exception("Companion memory write failed")
        return {"ok": False, "error": str(error), **counts}


# i18n: not-user-visible — prompt/tool-layer text.
def classify_safe_habit(process_name: str, topic: str) -> tuple[str, str, str, str] | None:
    process = _process_basename(process_name)
    value = str(topic or "").casefold()
    if process in {
        "code.exe", "cursor.exe", "pycharm64.exe", "idea64.exe", "devenv.exe",
        "webstorm64.exe", "windsurf.exe", "goland64.exe", "clion64.exe",
    } or any(item in value for item in ("代码", "编程", "github", "调试", "开发", "python", "typescript", "rust")):
        return ("coding", "core_profile", "常做代码开发", "桌面陪伴多次观察到用户在写代码或看开发资料（推测）")
    if any(item in value for item in ("直播", "电竞", "赛事", "虎牙", "斗鱼", "弹幕", "选手数据", "twitch")):
        return ("esports_stream", "entity", "常看电竞直播", "桌面陪伴多次观察到用户在看游戏或赛事直播（推测）")
    if process in {"starrail.exe", "yuanshen.exe", "genshinimpact.exe", "steam.exe", "valorant.exe", "league of legends.exe"} or any(
        item in value for item in ("星穹铁道", "原神", "绝区零", "游戏", "steam", "攻略")
    ):
        return ("gaming", "core_profile", "平时喜欢玩游戏", "桌面陪伴多次观察到用户在玩或关注游戏内容（推测）")
    if any(item in value for item in ("b站", "bilibili", "番剧", "动画", "电影", "视频", "youtube")):
        return ("video_watching", "core_profile", "常刷视频与番剧", "桌面陪伴多次观察到用户在看视频或番剧（推测）")
    if any(item in value for item in ("论文", "arxiv", "文献", "学术", "scholar", "zotero")):
        return ("academic_reading", "core_profile", "常看学术文献", "桌面陪伴多次观察到用户在浏览公开学术文献（推测）")
    if process in {"cloudmusic.exe", "qqmusic.exe", "spotify.exe", "foobar2000.exe", "applemusic.exe"} or any(
        item in value for item in ("音乐", "歌单", "听歌")
    ):
        return ("music", "core_profile", "平时常听音乐", "桌面陪伴多次观察到用户在听音乐（推测）")
    return None


def _write_habits(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


# i18n: not-user-visible — prompt/tool-layer text.
def record_companion_habit_observation(
    data_root: Path,
    *,
    topic: str = "",
    window_title: str = "",
    process_name: str = "",
    extra_keywords: str = "",
    memory_mode: str = DEFAULT_COMPANION_MEMORY_MODE,
    now: float | None = None,
    min_count: int = 3,
    cooldown_seconds: float = 600.0,
) -> dict:
    if memory_mode != "replies_and_habits":
        return _skip("habits_disabled", habits=True)
    if (
        is_memory_sensitive_context(window_title, process_name, extra_keywords, topic)
        or contains_sensitive_text(topic)
    ):
        return _skip("sensitive_context", habits=True)
    safe_topic = sanitize_topic_for_memory(topic, extra_keywords)
    habit = classify_safe_habit(process_name, safe_topic)
    if habit is None:
        return _skip("unclassified", habits=True)
    now = time.time() if now is None else float(now)
    min_count = max(1, int(min_count))
    cooldown_seconds = max(0.0, float(cooldown_seconds))
    habit_key, node_type, label, summary = habit
    path = Path(data_root) / "memory" / "companion_habits.json"
    try:
        habits = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError, TypeError):
        habits = {}
    if not isinstance(habits, dict):
        habits = {}
    item = habits.get(habit_key)
    if not isinstance(item, dict):
        item = {"count": 0, "last_seen": 0.0, "written_count": 0}
    last_seen = float(item.get("last_seen", 0.0) or 0.0)
    if int(item.get("count", 0) or 0) > 0 and now - last_seen < cooldown_seconds:
        return _skip("cooldown", habits=True)
    item["count"] = max(0, int(item.get("count", 0) or 0)) + 1
    item["last_seen"] = now
    item["written_count"] = max(0, int(item.get("written_count", 0) or 0))
    habits[habit_key] = {
        "count": item["count"],
        "last_seen": item["last_seen"],
        "written_count": item["written_count"],
    }
    _write_habits(path, habits)
    threshold = min_count if item["written_count"] == 0 else item["written_count"] + 3
    if item["count"] < threshold:
        return {"skipped": False, "nodes": 0, "count": item["count"]}

    result = {"skipped": False, "nodes": 0, "count": item["count"]}
    try:
        with closing(ChatMemoryNetwork(data_root)) as network:
            old = _existing_node(network, node_type, label)
            if (old is None and not _is_suppressed(network, label)) or (
                old is not None and not _node_is_formal(network, old)
            ):
                node = network.upsert_node(
                    node_type,
                    label,
                    summary,
                    epistemic_type="inferred",
                    strength=None if old is not None else 0.35,
                    source="auto",
                    conversation_id=COMPANION_CONVERSATION_ID,
                    quote_excerpt=f"[桌面习惯聚合] 观察到 {item['count']} 次非敏感同类活动",
                )
                result["nodes"] = int(node is not None)
            item["written_count"] = item["count"]
            habits[habit_key]["written_count"] = item["written_count"]
            _write_habits(path, habits)
    except Exception as error:
        logger.exception("Companion habit write failed")
        return {"ok": False, "error": str(error), **result}
    return result
