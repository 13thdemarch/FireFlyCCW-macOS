"""Local search preferences with redacted snapshots and environment key fallback."""

import copy
import json
import os
import tempfile
from pathlib import Path

from fireflyccw.api_profiles import DATA_ROOT, data_paths
from .i18n import tr

SEARCH_SETTINGS_PATH = DATA_ROOT / "search-settings.json"
STRATEGIES = {"auto", "keenable", "tavily", "bing"}
DEFAULTS = {
    "version": 1,
    "enabled": True,
    "strategy": "auto",
    "fallback_bing": True,
    "keenable": {"api_key": "", "mode": "realtime"},
    "tavily": {"api_key": "", "search_depth": "basic"},
}
OPTIONS = {
    "keenable": ("mode", {"realtime", "pro"}),
    "tavily": ("search_depth", {"basic", "advanced"}),
}


def validate_key(value):
    if (not isinstance(value, str) or len(value) > 8192
            or any(ord(char) < 32 for char in value)):
        raise ValueError(tr("搜索密钥必须为文本，最多 8192 字符，且不能包含控制字符。"))
    return value.strip()


class SearchSettings:
    def __init__(self, path=None, environ=None):
        self.path = Path(path) if path is not None else data_paths(environ)[1] / "search-settings.json"
        self.environ = os.environ if environ is None else environ
        self.data = copy.deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.data = self.updated(DEFAULTS, data)
            except (ValueError, TypeError):
                raise ValueError(tr("本地搜索配置无法读取，请检查 search-settings.json。")) from None
        else:
            strategy = self.environ.get("FIREFLY_SEARCH_PROVIDER")
            if isinstance(strategy, str) and strategy.strip().lower() in STRATEGIES:
                self.data["strategy"] = strategy.strip().lower()

    @staticmethod
    def updated(existing, payload):
        if not isinstance(payload, dict):
            raise ValueError(tr("搜索设置数据无效。"))
        data = copy.deepcopy(existing)
        if "version" in payload and (
            type(payload["version"]) is not int or payload["version"] != 1
        ):
            raise ValueError(tr("搜索配置版本无效。"))
        for field in ("enabled", "fallback_bing"):
            if field in payload:
                if type(payload[field]) is not bool:
                    raise ValueError(tr("搜索开关必须为布尔值。"))
                data[field] = payload[field]
        if "strategy" in payload:
            if not isinstance(payload["strategy"], str) or payload["strategy"] not in STRATEGIES:
                raise ValueError(tr("搜索策略无效。"))
            data["strategy"] = payload["strategy"]
        for provider, (option, allowed) in OPTIONS.items():
            if provider not in payload:
                continue
            form = payload[provider]
            if not isinstance(form, dict):
                raise ValueError(tr("搜索服务配置无效。"))
            if option in form:
                if not isinstance(form[option], str) or form[option] not in allowed:
                    raise ValueError(tr("搜索模式无效。"))
                data[provider][option] = form[option]
            clear = form.get("clear_key", False)
            if type(clear) is not bool:
                raise ValueError(tr("清除密钥标记必须为布尔值。"))
            key = validate_key(form.get("api_key", ""))
            if clear or key:
                data[provider]["api_key"] = "" if clear else key
        return data

    def effective_config(self, overrides=None):
        data = self.updated(self.data, {} if overrides is None else overrides)
        for provider in OPTIONS:
            if not data[provider]["api_key"]:
                data[provider]["api_key"] = validate_key(
                    self.environ.get(f"{provider.upper()}_API_KEY", "")
                )
        return data

    def snapshot(self):
        config = self.effective_config()
        snapshot = {field: config[field] for field in ("enabled", "strategy", "fallback_bing")}
        for provider, (option, _) in OPTIONS.items():
            has_key = bool(config[provider]["api_key"])
            snapshot[provider] = {
                "has_key": has_key,
                "key_source": "saved" if self.data[provider]["api_key"] else "env" if has_key else "none",
                option: config[provider][option],
            }
        return snapshot

    def save(self, payload):
        data = self.updated(self.data, payload)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".search-settings-", dir=self.path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            try:
                os.chmod(temporary, 0o600)
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        self.data = data
