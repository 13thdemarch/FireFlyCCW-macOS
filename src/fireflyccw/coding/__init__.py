"""Repository tools and source-file helpers for code mode."""

from .permissions import (
    PERMISSION_MODES,
    SessionPermissionState,
    classify_command_risk,
    normalize_prefix,
)
from .shell import (
    DEFAULT_TIMEOUT,
    MAX_OUTPUT_BYTES,
    MAX_TIMEOUT,
    kill_process_tree,
    redact_sensitive_text,
    sanitize_env,
    shell_tool,
)
from .tools import (
    BINARY_EXTENSIONS,
    IGNORED_DIRS,
    IgnoreRules,
    coding_tools,
    is_binary,
    is_link,
    match_glob,
    read_text_file,
    resolve_path,
)
from .context import (
    CODE_MODES,
    READONLY_CODE_MODES,
    code_mode_directive,
    render_context_refs,
    search_context_items,
)

__all__ = [
    "BINARY_EXTENSIONS", "IGNORED_DIRS", "IgnoreRules", "coding_tools",
    "is_binary", "is_link", "match_glob", "read_text_file", "resolve_path",
    "PERMISSION_MODES", "SessionPermissionState", "classify_command_risk",
    "normalize_prefix", "MAX_OUTPUT_BYTES", "DEFAULT_TIMEOUT", "MAX_TIMEOUT",
    "sanitize_env", "kill_process_tree", "redact_sensitive_text", "shell_tool",
    "CODE_MODES", "READONLY_CODE_MODES", "code_mode_directive",
    "search_context_items", "render_context_refs",
]
