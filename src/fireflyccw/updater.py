"""In-app update discovery and packaged-wheel hot updates."""

from __future__ import annotations

import hashlib
import http.client
import importlib.metadata
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from functools import total_ordering
from pathlib import Path
from typing import Callable

from .i18n import tr


# Release feed source of truth. FIREFLY_UPDATE_REPO points the updater at a
# fork/channel without a code edit; releases must publish latest.json and the
# wheel assets the manifest references.
UPDATE_REPO = os.environ.get("FIREFLY_UPDATE_REPO", "13thdemarch/FireFlyCCW-macOS")
UPDATE_FEED_URL = f"https://github.com/{UPDATE_REPO}/releases/latest/download/latest.json"
GITHUB_RELEASES_URL = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
DEFAULT_RELEASE_PAGE = f"https://github.com/{UPDATE_REPO}/releases/latest"
DEFAULT_MANIFEST_URL = UPDATE_FEED_URL
# Mirror only our own release repository (fork or upstream) releases; custom
# feeds are never forwarded to a third party.
_MIRRORED_REPO_PREFIXES = tuple(
    dict.fromkeys(
        (
            f"https://github.com/{UPDATE_REPO}/",
            "https://github.com/whereareme/FireFlyCCW/",
        )
    )
)
GITHUB_MIRRORS = ("https://gh-proxy.com/", "https://ghfast.top/")
PYPI_MIRRORS = (
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple/",
    "https://mirrors.cloud.tencent.com/pypi/simple",
    "https://pypi.org/simple",
)
_VERSION_RE = re.compile(r"^[vV]?\s*(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
_SHA_RE = re.compile(r"(?i)\b([0-9a-f]{64})\s+\*?(.+?)\s*$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_WHEEL_FILENAME_RE = re.compile(r"^fireflyccw-[A-Za-z0-9._-]+\.whl$")
_REQUIREMENTS_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.txt$")
logger = logging.getLogger(__name__)


class UpdateError(RuntimeError):
    """A user-facing update failure."""


@total_ordering
@dataclass(frozen=True)
class ParsedVersion:
    release: tuple[int, ...]
    prerelease: tuple[tuple[int, object], ...]

    def _release(self):
        release = self.release
        while len(release) > 1 and release[-1] == 0:
            release = release[:-1]
        return release

    def __eq__(self, other):
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return self._release() == other._release() and self.prerelease == other.prerelease

    def __lt__(self, other):
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        if self._release() != other._release():
            return self._release() < other._release()
        if not self.prerelease:
            return False
        if not other.prerelease:
            return True
        for left, right in zip(self.prerelease, other.prerelease):
            if left == right:
                continue
            if left[0] != right[0]:
                return left[0] < right[0]
            return left[1] < right[1]
        return len(self.prerelease) < len(other.prerelease)

    def __str__(self) -> str:
        release = ".".join(str(part) for part in self.release)
        if not self.prerelease:
            return release
        return f"{release}-" + ".".join(str(part[1]) for part in self.prerelease)


def parse_version(value: str) -> ParsedVersion:
    if not isinstance(value, str):
        raise ValueError(tr("版本号必须是文本。"))
    match = _VERSION_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(tr("版本号格式无效：{value1}", value1=value[:80]))
    release = tuple(int(part) for part in match.group(1).split("."))
    prerelease = []
    for part in (match.group(2).split(".") if match.group(2) else ()):
        if not part:
            raise ValueError(tr("版本号预发布标签无效。"))
        if part.isdigit():
            prerelease.append((0, int(part)))
        else:
            prerelease.append((1, part.lower()))
    return ParsedVersion(release, tuple(prerelease))


def is_newer_version(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


def current_app_version() -> str:
    try:
        return importlib.metadata.version("fireflyccw")
    except importlib.metadata.PackageNotFoundError:
        pass
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        return str(data["project"]["version"]).strip()
    except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError):
        return "0.1.0"


def validate_update_url(url: str) -> str:
    if not isinstance(url, str):
        raise UpdateError(tr("更新地址无效。"))
    candidate = url.strip()
    if any(char in candidate for char in ("\r", "\n", "\x00")):
        raise UpdateError(tr("更新地址无效。"))
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise UpdateError(tr("更新地址只允许使用 http:// 或 https://。"))
    return candidate


def _safe_url(value, *, required=False):
    if not value:
        if required:
            raise UpdateError(tr("更新清单缺少下载地址。"))
        return ""
    return validate_update_url(str(value))


def _fetch_bytes(url: str, *, timeout: int) -> bytes:
    try:
        request = urllib.request.Request(
            validate_update_url(url),
            headers={"User-Agent": f"FireFlyCCW/{current_app_version()}"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            final_url = response.geturl() if hasattr(response, "geturl") else url
            validate_update_url(final_url)
            if urllib.parse.urlsplit(url).scheme.lower() == "https" and urllib.parse.urlsplit(final_url).scheme.lower() != "https":
                raise UpdateError(tr("更新地址禁止从 HTTPS 降级到 HTTP。"))
            return response.read()
    except urllib.error.HTTPError as error:
        failure = UpdateError(tr("更新服务器返回 HTTP {value1}。", value1=error.code))
        failure.status_code = error.code
        raise failure from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, UnicodeDecodeError, ValueError):
        raise UpdateError(tr("无法连接更新服务器，请检查网络后重试。")) from None


def _github_candidate_urls(url: str, *, allow_mirrors: bool = True, environ=None) -> list[str]:
    validate_update_url(url)
    candidates = [url]
    if allow_mirrors and url.startswith(_MIRRORED_REPO_PREFIXES):
        environ = os.environ if environ is None else environ
        configured = re.split(r"[\s,]+", environ.get("FIREFLY_GITHUB_MIRRORS", "").strip())
        mirrors = configured if any(configured) else list(GITHUB_MIRRORS)
        for mirror in mirrors:
            mirror = mirror.strip()
            if not mirror:
                continue
            try:
                if urllib.parse.urlsplit(mirror).scheme.lower() != "https":
                    continue
                validate_update_url(mirror)
            except UpdateError:
                continue
            candidates.append(f"{mirror.rstrip('/')}/{url}")
    return candidates


def _fetch_json(url: str, *, timeout: int = 15) -> dict:
    try:
        payload = json.loads(_fetch_bytes(url, timeout=timeout).decode("utf-8"))
    except json.JSONDecodeError:
        raise UpdateError(tr("更新清单格式无效。")) from None
    if not isinstance(payload, dict):
        raise UpdateError(tr("更新清单格式无效。"))
    return payload


def _parse_checksums(text: str) -> dict[str, str]:
    result = {}
    for line in text.splitlines():
        match = _SHA_RE.match(line.strip())
        if match:
            result[Path(match.group(2).strip().strip('"')).name] = match.group(1).lower()
    return result


def _asset_map(release: dict) -> dict[str, dict]:
    assets = {}
    for asset in release.get("assets", []):
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            continue
        name = asset["name"]
        url = asset.get("browser_download_url")
        if url:
            assets[name] = {"filename": name, "url": _safe_url(url)}
    return assets


def _github_manifest(release: dict) -> dict:
    assets = _asset_map(release)
    wheel = next((item for name, item in assets.items() if name.startswith("fireflyccw-") and name.endswith(".whl")), None)
    requirements = assets.get("requirements.lock.txt")
    checksums = assets.get("SHA256SUMS.txt")
    checksums_map = {}
    if checksums and (wheel is not None or requirements is not None):
        checksum_text = None
        for candidate in _github_candidate_urls(checksums["url"]):
            try:
                checksum_text = _fetch_bytes(candidate, timeout=15).decode("utf-8", "replace")
                break
            except UpdateError:
                continue
        if checksum_text is not None:
            checksums_map = _parse_checksums(checksum_text)
    if wheel is not None:
        wheel["sha256"] = checksums_map.get(wheel["filename"], "")
    if requirements is not None:
        requirements["sha256"] = checksums_map.get(requirements["filename"], "")
    tag = str(release.get("tag_name") or "").strip()
    version = tag.lstrip("vV") or str(release.get("name") or "").strip()
    return {
        "version": version,
        "tag": tag or f"v{version}",
        "published_at": release.get("published_at") or "",
        "notes": str(release.get("body") or ""),
        "release_url": _safe_url(release.get("html_url") or DEFAULT_RELEASE_PAGE),
        "wheel": wheel,
        "requirements": requirements,
        "checksums_url": checksums["url"] if checksums else "",
    }


def _normalize_manifest(manifest: dict, *, require_wheel: bool = False) -> dict:
    try:
        version = str(manifest["version"]).strip().lstrip("vV")
        parse_version(version)
    except (KeyError, TypeError, ValueError):
        raise UpdateError(tr("更新清单缺少有效版本号。")) from None
    result = dict(manifest)
    result["version"] = version
    result["notes"] = str(manifest.get("notes") or "")
    result["release_url"] = _safe_url(manifest.get("release_url") or DEFAULT_RELEASE_PAGE)
    wheel = manifest.get("wheel")
    if isinstance(wheel, str):
        wheel = {"filename": Path(urllib.parse.urlsplit(wheel).path).name, "url": wheel}
    if wheel is None:
        if require_wheel:
            raise UpdateError(tr("更新清单缺少 wheel。"))
        result["wheel"] = None
    elif not isinstance(wheel, dict):
        raise UpdateError(tr("更新清单缺少 wheel。"))
    else:
        wheel = dict(wheel)
        wheel["filename"] = str(wheel.get("filename") or Path(urllib.parse.urlsplit(str(wheel.get("url") or "")).path).name)
        if not _WHEEL_FILENAME_RE.fullmatch(wheel["filename"]):
            raise UpdateError(tr("更新清单中的 wheel 文件名无效。"))
        wheel["url"] = _safe_url(wheel.get("url"), required=True)
        wheel["sha256"] = str(wheel.get("sha256") or "")
        result["wheel"] = wheel
    requirements = manifest.get("requirements")
    if isinstance(requirements, str):
        requirements = {"filename": Path(urllib.parse.urlsplit(requirements).path).name, "url": requirements}
    if isinstance(requirements, dict):
        requirements = dict(requirements)
        requirements["filename"] = str(
            requirements.get("filename")
            or Path(urllib.parse.urlsplit(str(requirements.get("url") or "")).path).name
            or "requirements.lock.txt"
        )
        if (
            not _REQUIREMENTS_FILENAME_RE.fullmatch(requirements["filename"])
            or (result["wheel"] is not None and requirements["filename"] == result["wheel"]["filename"])
        ):
            raise UpdateError(tr("更新清单中的 requirements 文件名无效。"))
        requirements["url"] = _safe_url(requirements.get("url"), required=True)
        requirements["sha256"] = str(requirements.get("sha256") or "")
        result["requirements"] = requirements
    else:
        result["requirements"] = None
    if manifest.get("checksums_url"):
        result["checksums_url"] = _safe_url(manifest["checksums_url"])
    return result


def resolve_update_manifest(feed_url: str | None = None) -> dict:
    custom = feed_url or os.environ.get("FIREFLY_UPDATE_URL")
    url = validate_update_url(custom or DEFAULT_MANIFEST_URL)
    if not custom:
        for candidate in _github_candidate_urls(DEFAULT_MANIFEST_URL):
            try:
                return _normalize_manifest(_fetch_json(candidate, timeout=10))
            except UpdateError:
                continue
        return _normalize_manifest(_github_manifest(_fetch_json(GITHUB_RELEASES_URL, timeout=12)))
    try:
        return _normalize_manifest(_fetch_json(url))
    except UpdateError as error:
        if getattr(error, "status_code", None) == 404:
            raise UpdateError(tr("自定义更新源未找到 latest.json。")) from None
        raise


def source_checkout(source_root: Path | None = None) -> bool:
    source_root = Path(source_root) if source_root is not None else Path(__file__).resolve().parents[2]
    return (source_root / "pyproject.toml").is_file() and (source_root / ".git").exists()


def deployment_info(*, source_root: Path | None = None, bundle_root: Path | None = None) -> dict:
    source = source_checkout(source_root) if (source_root is not None or bundle_root is None) else False
    bundle = Path(bundle_root) if bundle_root is not None else None
    if bundle is None:
        executable = Path(sys.executable)
        for candidate in (executable.parent.parent.parent, executable.parent.parent):
            if (candidate / "app").is_dir():
                bundle = candidate
                break
    bundle = bundle.resolve() if bundle is not None else None
    app_root = bundle / "app" if bundle else None
    try:
        importlib.metadata.distribution("fireflyccw")
        installed_distribution = True
    except importlib.metadata.PackageNotFoundError:
        installed_distribution = False
    if source:
        reason = tr("当前以源码模式运行，请使用 git pull 更新，或点击前往发布页下载安装包。")
    elif (app_root is not None and app_root.is_dir()) or installed_distribution:
        reason = ""
    else:
        reason = tr("当前安装方式不支持增量热更新，请下载完整安装包。")
    return {
        "source_checkout": source,
        "bundle_root": bundle,
        "app_root": app_root,
        "venv_root": bundle / ".venv" if bundle else None,
        "can_hot_update": bool(not source and ((app_root is not None and app_root.is_dir()) or installed_distribution)),
        "hot_update_reason": reason,
    }


def check_for_updates(
    *,
    feed_url: str | None = None,
    current: str | None = None,
    source_root: Path | None = None,
    bundle_root: Path | None = None,
) -> dict:
    current = current or current_app_version()
    manifest = resolve_update_manifest(feed_url)
    available = is_newer_version(manifest["version"], current)
    deployment = deployment_info(source_root=source_root, bundle_root=bundle_root)
    can_hot_update = bool(deployment["can_hot_update"] and manifest.get("wheel") is not None)
    hot_update_reason = deployment["hot_update_reason"]
    if not hot_update_reason and available and manifest.get("wheel") is None:
        hot_update_reason = tr("该版本未附带增量热更新包，请前往发布页下载安装包。")
    return {
        "ok": True,
        "available": available,
        "current_version": current,
        "latest_version": manifest["version"],
        "published_at": manifest.get("published_at", ""),
        "notes": manifest.get("notes", ""),
        "release_url": manifest.get("release_url", DEFAULT_RELEASE_PAGE),
        "can_hot_update": can_hot_update,
        "hot_update_reason": hot_update_reason,
        "manifest": manifest,
    }


def _find_uv(bundle_root: Path | None = None, environ=None) -> Path | None:
    environ = os.environ if environ is None else environ
    candidates = []
    if bundle_root is not None:
        candidates.append(Path(bundle_root) / "app" / "bin" / "uv.exe")
    found = shutil.which("uv", path=environ.get("PATH"))
    if found:
        candidates.append(Path(found))
    candidates.extend(
        Path(value) / "uv.exe"
        for value in (
            Path.home() / ".local" / "bin",
            Path.home() / ".cargo" / "bin",
        *([Path(environ["LOCALAPPDATA"]) / "Programs" / "uv"] if environ.get("LOCALAPPDATA", "").strip() else []),
        )
    )
    return next((path.resolve() for path in candidates if path.is_file()), None)


def _download(
    url: str,
    path: Path,
    *,
    timeout: int,
    stage: str,
    progress: Callable[[str, int, str], None] | None,
    sha256: str = "",
) -> Path:
    if sha256 and not _SHA256_RE.fullmatch(sha256):
        raise UpdateError(tr("{value1} 缺少有效的 SHA-256。", value1=path.name))
    if sha256 and path.is_file():
        try:
            if sha256_file(path).lower() == sha256.lower():
                if progress:
                    progress(stage, 100, tr("{value1} 已校验，直接使用本地缓存。", value1=path.name))
                return path
        except OSError:
            pass
    candidates = _github_candidate_urls(validate_update_url(url))
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + ".part")
    last_error = None
    hash_mismatch = False
    for candidate in candidates:
        try:
            request = urllib.request.Request(candidate, headers={"User-Agent": f"FireFlyCCW/{current_app_version()}"})
            with urllib.request.urlopen(request, timeout=timeout) as response, partial.open("wb") as output:
                final_url = response.geturl() if hasattr(response, "geturl") else candidate
                validate_update_url(final_url)
                if urllib.parse.urlsplit(candidate).scheme.lower() == "https" and urllib.parse.urlsplit(final_url).scheme.lower() != "https":
                    raise UpdateError(tr("下载地址禁止从 HTTPS 降级到 HTTP。"))
                total = int(response.headers.get("Content-Length") or 0)
                downloaded = 0
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
                    downloaded += len(chunk)
                    if progress:
                        progress(stage, int(downloaded * 100 / total) if total else 0, tr("正在下载 {value1}…", value1=path.name))
            if sha256 and sha256_file(partial).lower() != sha256.lower():
                partial.unlink(missing_ok=True)
                hash_mismatch = True
                logger.warning("update download sha256 mismatch candidate=%s file=%s", candidate, path.name)
                continue
            partial.replace(path)
            break
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, http.client.HTTPException, UnicodeDecodeError, ValueError, UpdateError) as error:
            last_error = error
            logger.warning("update download attempt failed candidate=%s error=%s", candidate, error)
            partial.unlink(missing_ok=True)
    else:
        path.unlink(missing_ok=True)
        if hash_mismatch and last_error is None:
            raise UpdateError(tr("{value1} SHA-256 校验失败，更新已停止。", value1=path.name))
        if hash_mismatch:
            raise UpdateError(tr("{value1} SHA-256 校验失败，更新已停止。", value1=path.name)) from last_error
        raise UpdateError(tr("下载 {value1} 失败，请检查网络后重试。", value1=path.name)) from last_error
    if progress:
        progress(stage, 100, tr("{value1} 已下载并校验。", value1=path.name))
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest_hashes(manifest: dict) -> dict[str, str]:
    hashes = {}
    needed = [item for item in (manifest.get("wheel"), manifest.get("requirements")) if item]
    for item in needed:
        value = str(item.get("sha256") or "").lower()
        if value and not _SHA256_RE.fullmatch(value):
            raise UpdateError(tr("{value1} 缺少有效的 SHA-256。", value1=item['filename']))
        if value:
            hashes[item["filename"]] = value
    missing = [item for item in needed if item["filename"] not in hashes]
    if missing:
        if not manifest.get("checksums_url"):
            raise UpdateError(tr("更新清单缺少必需的 SHA-256。"))
        checksum_text = None
        for candidate in _github_candidate_urls(manifest["checksums_url"]):
            try:
                checksum_text = _fetch_bytes(candidate, timeout=15).decode("utf-8", "replace")
                break
            except UpdateError:
                continue
        if checksum_text is None:
            raise UpdateError(tr("无法下载 SHA-256 校验文件。"))
        for name, value in _parse_checksums(checksum_text).items():
            hashes.setdefault(name, value)
        if any(item["filename"] not in hashes or not _SHA256_RE.fullmatch(hashes[item["filename"]]) for item in missing):
            raise UpdateError(tr("更新清单缺少必需的 SHA-256。"))
    return hashes


def _format_command_error(error: Exception) -> str:
    detail = getattr(error, "stderr", None) or getattr(error, "stdout", None) or str(error)
    detail = re.sub(r"[\r\n\t]+", " ", str(detail)).strip()
    return detail[:160] or tr("未知错误")


def _run(command: list[str], *, runner=None, env=None):
    try:
        if runner is not None:
            return runner(command, env=env)
        kwargs = {"check": True, "capture_output": True, "text": True, "env": env, "timeout": 300, "encoding": "utf-8", "errors": "replace"}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.run(command, **kwargs)
    except (subprocess.CalledProcessError, OSError) as error:
        logger.warning("update command failed command=%r returncode=%s stderr=%s stdout=%s", command, getattr(error, "returncode", None), _format_command_error(error), getattr(error, "stdout", ""))
        raise



def _target_python() -> str:
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        sibling = executable.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return str(executable)


def _clean_install_env(environ=None) -> dict[str, str]:
    env = dict(os.environ if environ is None else environ)
    for name in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH"):
        env.pop(name, None)
    env.update({"UV_PYTHON_DOWNLOADS": "never", "UV_LINK_MODE": "copy"})
    return env


def _lock_failure(error: Exception) -> bool:
    text = _format_command_error(error).lower()
    return isinstance(error, PermissionError) or any(value in text for value in ("os error 5", "os error 32", "access is denied", "being used by another process"))

def _install_requirements(req_path: Path, *, uv: Path | None, runner=None, environ=None):
    environ = os.environ if environ is None else environ
    indexes = []
    for value in environ.get("FIREFLY_PYPI_MIRRORS", "").split():
        if value.strip() and value.strip() not in indexes:
            indexes.append(value.strip())
    for name in ("UV_DEFAULT_INDEX", "UV_INDEX_URL", "PIP_INDEX_URL"):
        value = environ.get(name, "").strip()
        if value and value not in indexes:
            indexes.append(value)
    if not indexes:
        indexes = list(PYPI_MIRRORS)
    last_error = None
    target_python = _target_python()
    install_env = _clean_install_env(environ)
    for index in indexes:
        command = (
            [str(uv), "pip", "install", "--python", target_python, "--break-system-packages", "--requirement", str(req_path)]
            if uv else [target_python, "-m", "pip", "install", "--break-system-packages", "--requirement", str(req_path)]
        )
        command += (["--default-index", index] if uv else ["--index-url", index])
        try:
            _run(command, runner=runner, env=install_env)
            return
        except Exception as error:
            last_error = error
    raise UpdateError(tr("更新依赖安装失败，已尝试所有可用 PyPI 镜像。")) from last_error


def _package_stamp(version: str, wheel_path: Path, requirements_path: Path | None = None) -> str:
    stamp_parts = [
        sha256_file(wheel_path),
        sha256_file(requirements_path) if requirements_path is not None and requirements_path.is_file() else "",
    ]
    return f"{version}-{hashlib.sha256(':'.join(stamp_parts).encode('ascii')).hexdigest()[:12]}"


def _safe_child(base: Path, name: str) -> Path:
    base = base.resolve()
    path = (base / name).resolve()
    if path.parent != base:
        raise UpdateError(tr("更新文件名越界。"))
    return path


def _atomic_copy(source: Path, destination: Path) -> None:
    temporary = destination.with_name(f".{destination.name}.tmp")
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise UpdateError(tr("写入更新文件失败。")) from error


def apply_hot_update(
    manifest: dict,
    *,
    data_root: Path,
    bundle_root: Path | None = None,
    source_root: Path | None = None,
    progress: Callable[[str, int, str], None] | None = None,
    runner=None,
    environ=None,
) -> dict:
    deployment = deployment_info(source_root=source_root, bundle_root=bundle_root)
    if not deployment["can_hot_update"]:
        raise UpdateError(deployment["hot_update_reason"])
    manifest = _normalize_manifest(manifest, require_wheel=True)
    data_root = Path(data_root)
    update_dir = data_root / "updates" / re.sub(r"[^A-Za-z0-9._-]", "_", manifest["version"])
    hashes = _manifest_hashes(manifest)
    wheel = _download(
        manifest["wheel"]["url"],
        _safe_child(update_dir, manifest["wheel"]["filename"]),
        timeout=120,
        stage="downloading",
        progress=progress,
        sha256=hashes.get(manifest["wheel"]["filename"], ""),
    )
    app_root = deployment["app_root"]
    local_req = (app_root / "requirements.lock.txt") if app_root is not None else None
    requirements = None
    if manifest.get("requirements"):
        req_name = manifest["requirements"]["filename"]
        req_sha = hashes.get(req_name, "")
        if (
            local_req is not None
            and local_req.is_file()
            and req_sha
            and sha256_file(local_req).lower() == req_sha.lower()
        ):
            requirements = local_req
        else:
            requirements = _download(
                manifest["requirements"]["url"],
                _safe_child(update_dir, req_name),
                timeout=120,
                stage="downloading",
                progress=progress,
                sha256=req_sha,
            )
    if progress:
        progress("verifying", 100, tr("下载文件校验完成。"))
    uv = _find_uv(deployment["bundle_root"], environ=environ)
    if requirements is not None and (
        local_req is None
        or not local_req.is_file()
        or (requirements.resolve() != local_req.resolve() and local_req.read_bytes() != requirements.read_bytes())
    ):
        if progress:
            progress("installing", 15, tr("正在更新依赖…"))
        _install_requirements(requirements, uv=uv, runner=runner, environ=environ)
    target_python = _target_python()
    install_env = _clean_install_env(environ)
    command = (
        [str(uv), "pip", "install", "--python", target_python, "--break-system-packages", "--offline", "--link-mode=copy", "--cache-dir", str(update_dir / ".uv-cache"), "--no-deps", "--reinstall", str(wheel)]
        if uv else [target_python, "-m", "pip", "install", "--break-system-packages", "--no-index", "--no-deps", "--force-reinstall", str(wheel)]
    )
    if progress:
        progress("installing", 60, tr("正在安装 FireFlyCCW wheel…"))
    install_error = None
    for attempt in range(3):
        try:
            _run(command, runner=runner, env=install_env)
            install_error = None
            break
        except Exception as error:
            install_error = error
            if attempt < 2 and _lock_failure(error):
                import time
                time.sleep(0.5)
            else:
                break
    if install_error is not None and (uv is None or shutil.which("pip", path=install_env.get("PATH"))):
        fallback = [target_python, "-m", "pip", "install", "--break-system-packages", "--no-index", "--no-deps", "--force-reinstall", str(wheel)]
        try:
            _run(fallback, runner=runner, env=install_env)
            install_error = None
        except Exception as error:
            install_error = error
    if install_error is not None:
        reason = _format_command_error(install_error)
        if app_root is None or not app_root.is_dir():
            raise UpdateError(tr("FireFlyCCW wheel 安装失败：{value1}", value1=reason)) from install_error
        destination = _safe_child(app_root, wheel.name)
        _atomic_copy(wheel, destination)
        for old in app_root.glob("fireflyccw-*.whl"):
            if old != destination:
                old.unlink(missing_ok=True)
        if requirements is not None and requirements.resolve() != _safe_child(app_root, local_req.name).resolve():
            _atomic_copy(requirements, _safe_child(app_root, local_req.name))
        stamp_req = requirements or (local_req if local_req.is_file() else None)
        stamp = _package_stamp(manifest["version"], destination, stamp_req)
        for name, content in (
            ("package-stamp.txt", stamp + "\r\n"),
            ("pending-wheel.txt", wheel.name + "\r\n"),
        ):
            target = _safe_child(app_root, name)
            temporary = target.with_name(f".{target.name}.tmp")
            try:
                temporary.write_bytes(content.encode("ascii"))
                os.replace(temporary, target)
            except OSError as error:
                temporary.unlink(missing_ok=True)
                raise UpdateError(tr("写入待安装更新标记失败。")) from error
        if progress:
            progress("completed", 100, tr("已准备好 v{value1} 更新包，重启后将自动完成安装。", value1=manifest['version']))
        return {
            "ok": True,
            "version": manifest["version"],
            "message": tr("已准备好 v{value1} 更新包，请点击重启自动完成安装。", value1=manifest['version']),
            "restart_required": True,
            "deferred": True,
            "update_dir": str(update_dir),
        }
    if progress:
        progress("installing", 90, tr("正在同步启动包元数据…"))
    if app_root is not None and app_root.is_dir():
        (app_root / "pending-wheel.txt").unlink(missing_ok=True)
        destination = _safe_child(app_root, wheel.name)
        _atomic_copy(wheel, destination)
        for old in app_root.glob("fireflyccw-*.whl"):
            if old != destination:
                try:
                    old.unlink(missing_ok=True)
                except OSError as error:
                    raise UpdateError(tr("清理旧版 wheel 失败。")) from error
        if requirements is not None and requirements.resolve() != _safe_child(app_root, local_req.name).resolve():
            _atomic_copy(requirements, _safe_child(app_root, local_req.name))
        stamp_req = requirements or (local_req if local_req.is_file() else None)
        stamp = _package_stamp(manifest["version"], destination, stamp_req)
        stamp_bytes = (stamp + "\r\n").encode("ascii")
        for stamp_path in (_safe_child(app_root, "package-stamp.txt"),):
            temporary = stamp_path.with_name(f".{stamp_path.name}.tmp")
            try:
                temporary.write_bytes(stamp_bytes)
                os.replace(temporary, stamp_path)
            except OSError as error:
                temporary.unlink(missing_ok=True)
                raise UpdateError(tr("写入更新标记失败。")) from error
        stamp_targets = []
        venv_root = deployment["venv_root"]
        if venv_root is not None and venv_root.is_dir():
            stamp_targets.append(venv_root / ".fireflyccw-env-stamp")
        bundled_py_dir = app_root / "python"
        bundled_py_stamp = bundled_py_dir / ".fireflyccw-env-stamp"
        try:
            running_from_bundled_py = bundled_py_dir.is_dir() and Path(sys.executable).resolve().is_relative_to(bundled_py_dir.resolve())
        except OSError:
            running_from_bundled_py = False
        if bundled_py_dir.is_dir() and (running_from_bundled_py or bundled_py_stamp.is_file()):
            stamp_targets.append(bundled_py_stamp)
        for env_stamp_path in stamp_targets:
            temporary = env_stamp_path.with_name(f".{env_stamp_path.name}.tmp")
            try:
                temporary.write_bytes(stamp_bytes)
                os.replace(temporary, env_stamp_path)
            except OSError as error:
                temporary.unlink(missing_ok=True)
                raise UpdateError(tr("写入环境标记失败。")) from error
    if progress:
        progress("completed", 100, tr("已更新到 v{value1}，请重启生效。", value1=manifest['version']))
    return {
        "ok": True,
        "version": manifest["version"],
        "message": tr("已更新到 v{value1}，请重启生效。", value1=manifest['version']),
        "restart_required": True,
        "update_dir": str(update_dir),
    }
