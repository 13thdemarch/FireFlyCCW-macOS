"""Command risk classification and session-local execution permissions."""

from __future__ import annotations

import re
import shlex
import threading
from pathlib import PurePath
from ..i18n import tr

PERMISSION_MODES = ("request_review", "turbo")

_SHELL_META = ("|", "||", "&&", "&", ";", ">", "<", "`", "$((", "$(", "\n", "\r")
_GENERIC_INTERPRETERS = {"powershell", "pwsh", "cmd", "bash", "sh"}


def _command_text(command: str) -> str:
    return command if isinstance(command, str) else ""


def _risk_views(text: str) -> tuple[str, str]:
    lower = text.strip().casefold()
    compact = re.sub(r"\s+", " ", lower)
    debackticked = re.sub(r"`", "", compact)
    return compact, debackticked


def classify_command_risk(command: str) -> dict:
    """Classify a command before it reaches a shell."""
    text = _command_text(command)
    stripped = text.strip()
    if not stripped:
        return {"level": "high", "reason": tr("命令不能为空。"), "blocked": True}
    if "\x00" in text:
        return {"level": "high", "reason": tr("命令不能包含空字节。"), "blocked": True}

    compact, debackticked = _risk_views(text)
    views = (compact, debackticked)

    catastrophic = (
        (r"\bformat(?:\.com)?\s+[a-z]:", tr("磁盘格式化命令被禁止。")),
        (r"\bdiskpart\b", tr("磁盘分区命令被禁止。")),
        (r"\bmkfs(?:\.[\w.-]+)?\b", tr("文件系统格式化命令被禁止。")),
        (r"\brm\s+(?:-[a-z]*\s+)*-rf\s+(?:--\S+\s+)*(?:/\*?|/)(?:\s|$)", tr("根目录删除命令被禁止。")),
        (r"\brd\s+/[sq]\s+/[sq]\s+c:\\", tr("系统盘删除命令被禁止。")),
        (r"\bdel\s+/[sq]\s+/[sq]\s+c:\\", tr("系统盘删除命令被禁止。")),
        (
            r"\bremove-item\b.*\bc:\\(?:\\|\s|$).*-(?:recurse|force)\b"
            r"|\bremove-item\b.*-(?:recurse|force)\b.*\bc:\\",
            tr("系统盘删除命令被禁止。"),
        ),
        (r"\bshutdown(?:\.exe)?\s+/[sr]\b", tr("关机或重启命令被禁止。")),
        (r"\b(?:restart-computer|stop-computer)\b", tr("关机或重启命令被禁止。")),
    )
    for view in views:
        for pattern, reason in catastrophic:
            if re.search(pattern, view):
                return {"level": "high", "reason": reason, "blocked": True}

    high_risk = (
        (r"git\s+push\b.*(?:--force\b|(?:^|\s)-f(?:\s|$))", tr("Git 强制推送需要人工审批。")),
        (r"git\s+reset\b.*--hard\b", tr("Git 硬重置需要人工审批。")),
        (r"git\s+clean\b.*-fdx\b", tr("Git 清理未跟踪文件需要人工审批。")),
        (r"rm\s+(?:-[a-z]*\s+)*-rf\b", tr("递归强制删除需要人工审批。")),
        (r"remove-item\b.*-recurse\b", tr("递归删除需要人工审批。")),
        (r"reg(?:\.exe)?\s+delete\b", tr("注册表删除需要人工审批。")),
        (r"set-executionpolicy\b", tr("修改执行策略需要人工审批。")),
        (
            r"\b(?:invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget)\b[^;\r\n]*\|\s*"
            r"(?:iex|invoke-expression|sh|bash|powershell|pwsh|cmd|python|py|node)\b",
            tr("远程下载并管道执行需要人工审批。"),
        ),
        (r"\b(?:iex|invoke-expression)\b", tr("动态代码执行需要人工审批。")),
        (r"\[scriptblock\]::create\b", tr("动态代码执行需要人工审批。")),
        (r"\badd-type\b", tr("动态代码执行需要人工审批。")),
        (r"\bdownloadstring\b", tr("动态代码执行需要人工审批。")),
        (r"\bdownloadfile\b", tr("动态代码执行需要人工审批。")),
        (r"net\.webclient\b", tr("动态代码执行需要人工审批。")),
        (r"-(?:e|ec|enc|encodedcommand|encodedarguments)(?:\s|$)", tr("编码命令需要人工审批。")),
        (r"\bcertutil(?:\.exe)?\b[^\r\n]*-urlcache\b", tr("LOLBin 下载器需要人工审批。")),
        (r"\bbitsadmin(?:\.exe)?\b[^\r\n]*/transfer\b", tr("LOLBin 下载器需要人工审批。")),
        (r"\b(?:mshta|rundll32|regsvr32)(?:\.exe)?\b", tr("LOLBin 加载器需要人工审批。")),
        (r"\b(?:powershell|pwsh)(?:\.exe)?\b", tr("嵌套 Shell 需要人工审批。")),
        (r"\bcmd(?:\.exe)?\s+/[ck]\b", tr("嵌套 Shell 需要人工审批。")),
        (r"\b(?:start-process|saps)\b", tr("启动进程需要人工审批。")),
        (r"\b(?:bash|sh)\s+-c\b", tr("嵌套 Shell 需要人工审批。")),
        (r"\bwsl(?:\.exe)?\b", tr("嵌套 Shell 需要人工审批。")),
        (r"\b(?:get-childitem|gci|dir|ls|get-item)\s+env:", tr("读取环境变量需要人工审批。")),
        (r"\$\{?env:", tr("读取环境变量需要人工审批。")),
        (r"\[(?:system\.)?environment\]::getenvironmentvariable", tr("读取环境变量需要人工审批。")),
        (r"^\s*(?:printenv|env|set)\s*$", tr("读取环境变量需要人工审批。")),
    )
    for view in views:
        for pattern, reason in high_risk:
            if re.search(pattern, view):
                return {"level": "high", "reason": reason, "blocked": False}

    if "`" in text:
        return {"level": "high", "reason": tr("PowerShell 反引号混淆需要人工审批。"), "blocked": False}

    if any(token in text for token in _SHELL_META):
        return {"level": "medium", "reason": tr("复合命令需要人工审批。"), "blocked": False}

    medium_risk = (
        (r"\bpip(?:3)?\s+install\b", tr("依赖安装命令。")),
        (r"\buv\s+(?:add|sync)\b", tr("依赖同步或更新命令。")),
        (r"\b(?:npm|pnpm)\s+(?:install|i|add)\b", tr("依赖安装命令。")),
        (r"\byarn\s+(?:install|add)\b", tr("依赖安装命令。")),
        (r"\bgit\s+(?:commit|push|checkout|switch|merge|rebase)\b", tr("Git 命令可能修改仓库。")),
        (r"\b(?:cargo\s+(?:add|build)|go\s+build|make|cmake|docker\s+build)\b", tr("构建命令可能修改工作区或运行环境。")),
        (r"^(?:touch|mkdir|cp|copy|mv|move|rename|del|rm)\b", tr("文件系统命令可能修改工作区。")),
    )
    for matched, reason in medium_risk:
        if re.search(matched, compact):
            return {"level": "medium", "reason": reason, "blocked": False}

    low_risk = (
        r"pytest(?:\s|$)",
        r"uv\s+run\s+(?:--locked\s+)?pytest(?:\s|$)",
        r"(?:python|python3|py)\s+-m\s+(?:pytest|py_compile|unittest)(?:\s|$)",
        r"git\s+(?:status|diff|log|show|rev-parse)(?:\s|$)",
        r"git\s+branch(?!.*(?:\s|^)(?:-[dmcf]\S*|--delete|--move|--copy|--force)(?:\s|$))(?:\s|$)",
        r"ruff\s+check(?:\s|$)",
        r"ruff\s+format\s+--check(?:\s|$)",
        r"black\s+--check(?:\s|$)",
        r"(?:eslint|vitest|jest|flake8)(?:\s|$)",
        r"mypy(?:\s|$)",
        r"tsc\s+--noemit(?:\s|$)",
        r"python(?:3)?\s+--version(?:\s|$)",
        r"node(?:\.exe)?\s+-v(?:ersion)?(?:\s|$)",
        r"node(?:\.exe)?\s+--check(?:\s|$)",
        r"npm\s+(?:test|list|run\s+(?:test|lint|check))(?:\s|$)",
        r"(?:uv\s+)?pip(?:3)?\s+list(?:\s|$)",
        r"cargo\s+(?:check|test)(?:\s|$)",
        r"go\s+(?:test|vet)(?:\s|$)",
        r"(?:where|which)(?:\.exe)?\s+\S",
        r"(?:get-childitem|dir|ls)(?:\s|$)",
    )
    if any(re.match(pattern, compact) for pattern in low_risk):
        return {"level": "low", "reason": tr("只读或测试命令。"), "blocked": False}

    return {"level": "medium", "reason": tr("命令可能修改工作区或运行环境。"), "blocked": False}


def _strip_quotes(token: str) -> str:
    while len(token) >= 2 and token[0] == token[-1] and token[0] in "\"'":
        token = token[1:-1]
    return token


def _basename(token: str) -> str:
    return PurePath(token.replace("\\", "/")).name.casefold().removesuffix(".exe")


def normalize_prefix(command: str) -> str | None:
    """Return a safe short command prefix, or None for compound commands."""
    if not isinstance(command, str) or not command.strip() or any(marker in command for marker in _SHELL_META):
        return None
    try:
        tokens = shlex.split(command, posix=False)
    except ValueError:
        tokens = command.split()
    tokens = [_strip_quotes(token) for token in tokens if _strip_quotes(token)]
    if not tokens:
        return None

    executable = _basename(tokens[0])
    if executable in _GENERIC_INTERPRETERS:
        return None
    if executable in {"python", "python3", "py"} and len(tokens) > 1:
        if tokens[1].casefold() in {"-c", "-command"}:
            return None
        if tokens[1].casefold() == "-m" and len(tokens) >= 3:
            return " ".join(tokens[:3])
    if executable == "uv" and len(tokens) >= 3 and tokens[1].casefold() == "run":
        index = 2
        if index < len(tokens) and tokens[index].casefold() == "--locked":
            index += 1
        if index < len(tokens) and not tokens[index].startswith("-"):
            return " ".join(tokens[: index + 1])
        return None
    if executable in {"npm", "pnpm"} and len(tokens) >= 3 and tokens[1].casefold() == "run":
        return " ".join(tokens[:3])
    if executable == "yarn" and len(tokens) >= 2 and not tokens[1].startswith("-"):
        return " ".join(tokens[:2])
    if executable == "git" and len(tokens) >= 2 and not tokens[1].startswith("-"):
        return " ".join(tokens[:2])

    non_flags = [token for token in tokens if not token.startswith("-")]
    if not non_flags:
        return None
    return " ".join(non_flags[:2])


class SessionPermissionState:
    """Thread-safe permissions for one code-mode session."""

    def __init__(self, mode: str = "request_review", *, from_settings: bool = True):
        self._lock = threading.Lock()
        self.allowed_prefixes: set[str] = set()
        self._mode = "request_review"
        self._from_settings = bool(from_settings)
        self.set_mode(mode, from_settings=from_settings)

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    def set_mode(self, mode: str, *, from_settings: bool = False) -> None:
        if mode not in PERMISSION_MODES:
            raise ValueError(tr("未知权限模式：{mode}", mode=mode))
        with self._lock:
            self._mode = mode
            self._from_settings = bool(from_settings)

    def is_auto_approved(self, command: str, risk: dict | None = None) -> tuple[bool, str]:
        risk = risk or classify_command_risk(command)
        if risk.get("blocked"):
            return False, str(risk.get("reason") or tr("命令被禁止。"))
        if risk.get("level") == "high":
            return False, "high_risk_requires_approval"
        if self.mode == "turbo":
            return True, "turbo"
        prefix = normalize_prefix(command)
        with self._lock:
            allowed = prefix is not None and prefix.casefold() in self.allowed_prefixes
        if allowed:
            return True, f"session_prefix:{prefix}"
        return False, "requires_approval"

    def record_decision(self, action: str, command: str, prefix: str = "") -> None:
        if action != "allow_prefix":
            return
        risk = classify_command_risk(command)
        if risk.get("blocked") or risk.get("level") == "high":
            return
        normalized = normalize_prefix(command)
        candidate = (prefix or normalized or "").strip()
        if not normalized or candidate.casefold() != normalized.casefold():
            return
        with self._lock:
            self.allowed_prefixes.add(normalized.casefold())

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "mode": self._mode,
                "from_settings": self._from_settings,
                "allowed_prefixes": sorted(self.allowed_prefixes),
            }
