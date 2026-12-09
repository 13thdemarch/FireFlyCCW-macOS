"""OpenAI-compatible image generation client and Deep Agents tool."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import tempfile
import time
import urllib.error
import urllib.request
from functools import partial
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPHandler, HTTPRedirectHandler, HTTPSHandler, ProxyHandler

from langchain_core.tools import tool
from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImageReader
from .i18n import tr

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 64_000_000
MAX_IMAGE_DIMENSION = 16384
ALLOWED_SIZES = {"1024x1024", "1536x1024", "1024x1536", "1792x1024", "1024x1792"}
_DATA_IMAGE_RE = re.compile(
    r"data:image/(?:png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)",
    re.IGNORECASE,
)
_MD_IMAGE_URL_RE = re.compile(r"!\[[^\]]*\]\((https?://[^\s)]+)\)", re.IGNORECASE)
_TRANSIENT_STATUSES = {502, 503, 504}
_UNSUPPORTED_ENDPOINT_STATUSES = {404, 405, 501}
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_TUN_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
logger = logging.getLogger(__name__)

FIREFLY_CHARACTER_ANCHOR = (
    # i18n: not-user-visible — image-generation prompt.
    "Firefly (流萤) from Honkai: Star Rail. Use the supplied portrait as the model sheet for her head. Retain the spacing of her eyes, height of the open eyelids, taper of the jaw and length of the broad central fringe. Copy the eyes from the portrait, including the width of the vertical oval at the center: a softly filled turquoise oval with a rose rim and no dark central dot. The iris shades smoothly from deep blue through rose into warm ivory at its lower edge; retain the small off-center reflections. Keep the ivory-silver hair in clearly separated locks, the mint mark on her dark headband and the two pale leaf ornaments on the opposite side. Keep the broad flat highlights in the ivory hair and the clean two-tone shading on the face. Put the scene colors in the surroundings and edge light, keeping the skin and hair midtones close to the portrait. Use the requested pose, clothes, expression and surroundings."
)
_FIREFLY_ENGLISH_CHAR_RE = re.compile(
    r"\bfirefly\b.*\b(?:honkai|star\s*rail|hsr|girl|anime|character|portrait|selfie|waifu|cosplay)\b"
    r"|\b(?:honkai|star\s*rail|hsr|anime|character|portrait|selfie)\b.*\bfirefly\b",
    re.IGNORECASE,
)


def _is_firefly_character_prompt(prompt: str, caption: str = "", *, subject: str = "") -> bool:
    subj = str(subject or "").strip().lower()
    if subj in {"firefly", "流萤", "hsr_firefly"}:  # i18n: not-user-visible — sentinel keyword
        return True
    combined = f"{prompt or ''}\n{caption or ''}"
    if "流萤" in combined:  # i18n: not-user-visible — sentinel keyword
        return True
    return bool(_FIREFLY_ENGLISH_CHAR_RE.search(combined))


def enhance_character_prompt(prompt: str, caption: str = "", *, subject: str = "") -> str:
    """Attach canonical Firefly facial/hair/eye identity anchors when drawing Firefly, leaving outfit & other prompts free."""
    text = str(prompt or "").strip()
    if not text or not _is_firefly_character_prompt(text, caption, subject=subject):
        return text
    if text.startswith(FIREFLY_CHARACTER_ANCHOR):
        return text
    return f"{FIREFLY_CHARACTER_ANCHOR}\nScene, outfit & composition: {text}"


def _find_firefly_references(figures_dir: Path) -> list[Path]:
    ref_dir = Path(figures_dir).parent / "character_ref"
    if not ref_dir.is_dir() or ref_dir.is_symlink():
        return []
    found: list[Path] = []
    preferred_names = ("firefly_identity_detail", "firefly_identity", "firefly_face", "firefly_full", "firefly")
    exts = ("png", "jpg", "jpeg", "webp")
    seen: set[Path] = set()
    for stem in preferred_names:
        for ext in exts:
            candidate = ref_dir / f"{stem}.{ext}"
            try:
                if (
                    candidate not in seen
                    and candidate.is_file()
                    and not candidate.is_symlink()
                    and 0 < candidate.stat().st_size <= 10 * 1024 * 1024
                ):
                    found.append(candidate)
                    seen.add(candidate)
            except OSError:
                continue
        # The first canonical identity image is enough. Sending duplicate or
        # conflicting references makes the model average the character's face.
        if found:
            break
    return found[:1]


def _find_firefly_reference(figures_dir: Path) -> Path | None:
    refs = _find_firefly_references(figures_dir)
    return refs[0] if refs else None


def _check_public_ip(address: str, *, allow_tun_fake_ip: bool = False):
    ip = ipaddress.ip_address(address)
    if allow_tun_fake_ip and isinstance(ip, ipaddress.IPv4Address) and ip in _TUN_FAKE_IP_NET:
        return
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise ImageGenerationError(tr("图片下载地址必须指向公网，不能访问本机或内网。"))


def _validate_image_url(url: str, *, resolve_dns: bool) -> str:
    if not isinstance(url, str) or not url or any(ord(char) <= 32 for char in url) or "\\" in url:
        raise ImageGenerationError(tr("接口返回了无效的图片下载地址。"))
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").lower()
        if (
            parts.scheme not in {"http", "https"}
            or not host
            or parts.username is not None
            or parts.password is not None
            or host == "localhost"
            or host.endswith(_LOCAL_SUFFIXES)
            or "%" in host
            or parts.port == 0
        ):
            raise ValueError
    except ValueError:
        raise ImageGenerationError(tr("接口返回了无效的图片下载地址。")) from None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if resolve_dns:
            try:
                addresses = socket.getaddrinfo(
                    host, parts.port or (443 if parts.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            except OSError:
                raise ImageGenerationError(tr("图片下载地址无法安全解析。")) from None
            if not addresses:
                raise ImageGenerationError(tr("图片下载地址无法安全解析。"))
            for address in addresses:
                _check_public_ip(address[4][0], allow_tun_fake_ip=True)
    else:
        _check_public_ip(host, allow_tun_fake_ip=False)
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


def _public_connect(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
    host = str(address[0] or "").strip("[]")
    try:
        ipaddress.ip_address(host)
        allow_fake_ip = False
    except ValueError:
        allow_fake_ip = True
    try:
        addresses = socket.getaddrinfo(address[0], address[1], type=socket.SOCK_STREAM)
    except OSError as error:
        raise ImageGenerationError(tr("图片下载连接失败。")) from error
    for family, kind, proto, _, sockaddr in addresses:
        _check_public_ip(sockaddr[0], allow_tun_fake_ip=allow_fake_ip)
        sock = socket.socket(family, kind, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError:
            sock.close()
    raise ImageGenerationError(tr("图片下载连接失败。"))


def _safe_connection(cls, *args, **kwargs):
    connection = cls(*args, **kwargs)
    connection._create_connection = _public_connect
    return connection


class _SafeHTTPHandler(HTTPHandler):
    def http_open(self, request):
        return self.do_open(partial(_safe_connection, HTTPConnection), request)


class _SafeHTTPSHandler(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(partial(_safe_connection, HTTPSConnection), request, context=self._context)


class _SafeRedirectHandler(HTTPRedirectHandler):
    max_redirections = 5

    def __init__(self):
        super().__init__()
        self.redirects = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.redirects += 1
        if self.redirects > self.max_redirections:
            raise ImageGenerationError(tr("图片下载重定向次数过多。"))
        target = _validate_image_url(newurl, resolve_dns=True)
        request = super().redirect_request(req, fp, code, msg, headers, target)
        if request is not None and urlsplit(req.full_url).netloc != urlsplit(target).netloc:
            for name in list(request.headers):
                if name.lower() not in {"accept", "user-agent"}:
                    request.remove_header(name)
        return request


class ImageGenerationError(RuntimeError):
    """User-safe image generation error (never echoes API credentials)."""


def normalize_size(size: str | None) -> str:
    value = str(size or "").strip().lower()
    aliases = {
        "square": "1024x1024",
        "1:1": "1024x1024",
        "landscape": "1536x1024",
        "wide": "1536x1024",
        "3:2": "1536x1024",
        "16:9": "1536x1024",
        "portrait": "1024x1536",
        "tall": "1024x1536",
        "2:3": "1024x1536",
        "9:16": "1024x1536",
    }
    value = aliases.get(value, value)
    return value if value in ALLOWED_SIZES else "1024x1024"


def ensure_png_bytes(raw: bytes) -> bytes:
    """Return valid PNG bytes, transcoding JPEG/WebP/BMP via QImage when needed."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ImageGenerationError(tr("接口未返回有效的图像数据。"))
    data = bytes(raw)
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageGenerationError(tr("生成的图像体积超过 25 MB 上限。"))
    try:
        qt_data = QByteArray(data)
        buffer = QBuffer()
        try:
            buffer.setData(qt_data)
            if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                raise ImageGenerationError(tr("接口返回的图像数据无法解码。"))
            reader = QImageReader(buffer)
            size = reader.size()
            if (
                not size.isValid()
                or size.width() <= 0
                or size.height() <= 0
                or size.width() > MAX_IMAGE_DIMENSION
                or size.height() > MAX_IMAGE_DIMENSION
                or size.width() * size.height() > MAX_IMAGE_PIXELS
            ):
                raise ImageGenerationError(tr("生成的图像分辨率超过安全上限。"))
            if not reader.canRead():
                raise ImageGenerationError(tr("接口返回的图像数据无法解码。"))
            if data.startswith(PNG_MAGIC):
                return data
            image = reader.read()
            if image.isNull() or image.width() * image.height() > MAX_IMAGE_PIXELS:
                raise ImageGenerationError(tr("接口返回的图像数据无法解码。"))
            encoded_buffer = QBuffer()
            if not encoded_buffer.open(QIODevice.OpenModeFlag.WriteOnly):
                raise ImageGenerationError(tr("无法初始化 PNG 编码缓冲。"))
            try:
                if not image.save(encoded_buffer, "PNG"):
                    raise ImageGenerationError(tr("无法将图像转换为 PNG 格式。"))
                encoded = bytes(encoded_buffer.data())
            finally:
                encoded_buffer.close()
        finally:
            buffer.close()
        if not encoded.startswith(PNG_MAGIC):
            raise ImageGenerationError(tr("转换后的图像数据无效。"))
        return encoded
    except ImageGenerationError:
        raise
    except Exception as error:
        raise ImageGenerationError(tr("接口返回的图像格式不受支持或解码失败。")) from error


def _sanitize_error_status(status: int | None, body: str = "") -> str:
    lower = (body or "").lower()
    if status in (401, 403):
        return tr("生图认证失败（HTTP {status}），请检查所选 API 的密钥与生图权限。", status=status)
    if status == 404:
        return tr("当前 API 不支持该生图模型或生图接口（HTTP 404），请在设置中检查生图模型 ID。")
    if status == 429:
        return tr("生图接口限流或额度不足（HTTP 429），请稍后重试。")
    if status in _TRANSIENT_STATUSES:
        return tr("生图上游服务暂时繁忙或不可用（HTTP {status}），请稍后再试。", status=status)
    if status == 400:
        if "safety" in lower or "policy" in lower or "content_policy" in lower:
            return tr("画面描述未通过接口的内容安全审核（HTTP 400），请调整描述后重试。")
        return tr("生图请求被接口拒绝（HTTP 400），请检查生图模型 ID 是否支持生图参数。")
    if status:
        return tr("生图请求失败（HTTP {status}），请稍后重试或检查网关状态。", status=status)
    return tr("生图请求未能完成，请检查网络连接与网关状态。")


def _download_image_url(url: str, *, timeout: float, opener=urllib.request.urlopen) -> bytes:
    use_default = opener is None or opener is urllib.request.urlopen
    safe_url = _validate_image_url(url.strip(), resolve_dns=use_default)
    req = urllib.request.Request(safe_url, headers={"User-Agent": "FireFlyCCW/1.0"})
    try:
        if use_default:
            proxies = urllib.request.getproxies()
            handlers = (
                [ProxyHandler(), HTTPHandler(), HTTPSHandler()]
                if proxies.get("http") or proxies.get("https")
                else [ProxyHandler({}), _SafeHTTPHandler(), _SafeHTTPSHandler()]
            )
            opener = urllib.request.build_opener(*handlers, _SafeRedirectHandler())
            response = opener.open(req, timeout=timeout)
        else:
            response = opener(req, timeout=timeout)
        with response as resp:
            final_url = getattr(resp, "geturl", lambda: safe_url)()
            _validate_image_url(final_url, resolve_dns=use_default)
            if not use_default:
                data = resp.read(MAX_IMAGE_BYTES + 1)
            else:
                chunks, size = [], 0
                while size <= MAX_IMAGE_BYTES:
                    read_size = min(65536, MAX_IMAGE_BYTES + 1 - size)
                    chunk = resp.read(read_size)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                data = b"".join(chunks)
    except Exception as error:
        if isinstance(error, ImageGenerationError):
            raise
        raise ImageGenerationError(tr("图片生成成功但下载图片内容失败。")) from error
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageGenerationError(tr("下载的图像体积超过 25 MB 上限。"))
    return data


def _extract_images_api_result(body: dict, *, timeout: float, opener) -> tuple[bytes, str]:
    items = body.get("data")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise ImageGenerationError(tr("生图接口返回格式异常，未找到图像结果。"))
    first = items[0]
    revised = first.get("revised_prompt") if isinstance(first.get("revised_prompt"), str) else ""
    b64 = first.get("b64_json")
    if isinstance(b64, str) and b64.strip():
        try:
            return base64.b64decode(b64), revised.strip()
        except Exception as error:
            raise ImageGenerationError(tr("生图接口返回的 base64 图像数据损坏。")) from error
    url = first.get("url")
    if isinstance(url, str) and url.strip():
        return _download_image_url(url, timeout=timeout, opener=opener), revised.strip()
    raise ImageGenerationError(tr("生图接口未返回 b64_json 或 url 图像数据。"))


def _extract_chat_image_result(body: dict, *, timeout: float, opener) -> tuple[bytes, str]:
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ImageGenerationError(tr("生图兼容接口未返回有效内容。"))
    message = choices[0].get("message") or {}
    # 1. Provider-specific message.images array (e.g. OpenRouter / Gemini relays)
    images = message.get("images")
    if isinstance(images, list):
        for entry in images:
            if isinstance(entry, dict):
                url = (entry.get("image_url") or {}).get("url") if isinstance(entry.get("image_url"), dict) else entry.get("url")
                if isinstance(url, str):
                    match = _DATA_IMAGE_RE.search(url)
                    if match:
                        return base64.b64decode(re.sub(r"\s+", "", match.group(1))), ""
                    if url.startswith(("http://", "https://")):
                        return _download_image_url(url, timeout=timeout, opener=opener), ""
    content = message.get("content")
    # 2. Multimodal content blocks
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            url = (
                (block.get("image_url") or {}).get("url")
                if isinstance(block.get("image_url"), dict)
                else block.get("url")
            )
            if isinstance(url, str):
                match = _DATA_IMAGE_RE.search(url)
                if match:
                    return base64.b64decode(re.sub(r"\s+", "", match.group(1))), ""
                if url.startswith(("http://", "https://")):
                    return _download_image_url(url, timeout=timeout, opener=opener), ""
            b64 = block.get("b64_json") or block.get("data")
            if block.get("type") in {"image", "output_image"} and isinstance(b64, str) and b64.strip():
                return base64.b64decode(b64), ""
    # 3. Markdown data URL or image URL inside string content
    if isinstance(content, str) and content:
        match = _DATA_IMAGE_RE.search(content)
        if match:
            return base64.b64decode(re.sub(r"\s+", "", match.group(1))), ""
        url_match = _MD_IMAGE_URL_RE.search(content)
        if url_match:
            return _download_image_url(url_match.group(1), timeout=timeout, opener=opener), ""
    raise ImageGenerationError(tr("所选生图模型仅返回了文本，未生成图像。"))


def _post_json(url: str, key: str, payload: dict, *, timeout: float, opener) -> tuple[int, dict]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "FireFlyCCW/1.0",
        },
        method="POST",
    )
    with opener(req, timeout=timeout) as resp:
        raw = resp.read(MAX_IMAGE_BYTES + 2 * 1024 * 1024).decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except ValueError as error:
            raise ImageGenerationError(tr("生图接口返回了无法解析的非 JSON 响应。")) from error
        if not isinstance(body, dict):
            raise ImageGenerationError(tr("生图接口返回结构无效。"))
        return getattr(resp, "status", 200), body


def _post_multipart(
    url: str,
    key: str,
    fields: dict[str, str],
    file_fields: list[tuple[str, str, str, bytes]],
    *,
    timeout: float,
    opener,
) -> tuple[int, dict]:
    boundary = f"----FireFlyCCWBoundary{os.urandom(8).hex()}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8") + b"\r\n")
    for field_name, filename, content_type, data in file_fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
        )
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    req = urllib.request.Request(
        url,
        data=b"".join(chunks),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "FireFlyCCW/1.0",
        },
        method="POST",
    )
    with opener(req, timeout=timeout) as resp:
        raw = resp.read(MAX_IMAGE_BYTES + 2 * 1024 * 1024).decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except ValueError as error:
            raise ImageGenerationError(tr("生图接口返回了无法解析的非 JSON 响应。")) from error
        if not isinstance(body, dict):
            raise ImageGenerationError(tr("生图接口返回结构无效。"))
        return getattr(resp, "status", 200), body


def generate_image_bytes(
    prompt: str,
    *,
    settings: dict,
    size: str = "1024x1024",
    timeout: float = 150.0,
    retries: int = 1,
    opener=urllib.request.urlopen,
    sleeper=time.sleep,
    reference_image: bytes | None = None,
    reference_name: str = "reference.png",
    reference_images: list[tuple[str, bytes]] | None = None,
) -> tuple[bytes, str]:
    """Generate PNG image bytes using OpenAI-compatible /images/generations (with optional /images/edits or multimodal /chat/completions)."""
    text = str(prompt or "").strip()
    if not text:
        raise ImageGenerationError(tr("请提供清晰的画面描述（prompt）。"))
    if not isinstance(settings, dict):
        raise ImageGenerationError(tr("尚未配置生图模型，请在「设置 → 模型服务 → 生图模型」中选择。"))
    provider = str(settings.get("FIREFLY_PROVIDER") or "openai").strip().lower()
    if provider != "openai":
        raise ImageGenerationError(tr("当前生图功能需要 OpenAI 兼容接口，请在「设置 → 模型服务 → 生图模型」中改选 OpenAI 兼容站点。"))
    base = str(settings.get("OPENAI_BASE_URL") or "").strip().rstrip("/")
    key = str(settings.get("OPENAI_API_KEY") or "").strip()
    model = str(settings.get("FIREFLY_MODEL") or "").strip()
    if not base or not key or not model:
        raise ImageGenerationError(tr("生图模型配置不完整，请在「设置 → 模型服务 → 生图模型」中检查 API 与模型。"))

    clean_size = normalize_size(size)
    refs: list[tuple[str, bytes]] = []
    if reference_images:
        refs.extend((str(name or "reference.png"), bytes(data)) for name, data in reference_images if data)
    elif reference_image:
        refs.append((str(reference_name or "reference.png"), bytes(reference_image)))

    if refs:
        edits_url = f"{base}/images/edits"

        def _mime(name: str) -> str:
            return {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(
                Path(name).suffix.lower(), "image/png"
            )

        size_hint = {
            "1024x1536": "vertical 2:3 portrait aspect ratio",
            "1024x1792": "vertical 9:16 portrait aspect ratio",
            "1536x1024": "horizontal 3:2 landscape aspect ratio",
            "1792x1024": "horizontal 16:9 widescreen aspect ratio",
        }.get(clean_size, "1:1 square aspect ratio")

        edit_prompt = (
            f"Adapt the reference portrait to this scene ({size_hint}). Retain its character design and rendering. "
            "The reference clothing, background and camera angle need not be copied.\n" + text
        )
        if refs[0][0] == "firefly_identity_detail.png":
            edit_prompt = (
                "The lower strip is a magnified detail of the same eyes shown above. "
                "Use it for iris structure and highlights; output one scene without an inset or reference sheet.\n"
                + edit_prompt
            )
        attempts: list[tuple[dict[str, str], list[tuple[str, str, str, bytes]]]] = []
        if len(refs) > 1:
            multi_files = [
                ("image[]", Path(name).name or f"ref_{idx}.png", _mime(name), data)
                for idx, (name, data) in enumerate(refs)
            ]
            attempts.append(({"model": model, "prompt": edit_prompt, "size": clean_size, "input_fidelity": "high"}, multi_files))
            attempts.append(({"model": model, "prompt": edit_prompt, "size": clean_size}, multi_files))
        single_file = [("image", Path(refs[0][0]).name or "reference.png", _mime(refs[0][0]), refs[0][1])]
        attempts.append(({"model": model, "prompt": edit_prompt, "size": clean_size, "input_fidelity": "high"}, single_file))
        attempts.append(({"model": model, "prompt": edit_prompt, "size": clean_size}, single_file))

        for fields, file_fields in attempts:
            try:
                _, body = _post_multipart(
                    edits_url,
                    key,
                    fields,
                    file_fields,
                    timeout=timeout,
                    opener=opener,
                )
                raw_bytes, revised = _extract_images_api_result(body, timeout=timeout, opener=opener)
                return ensure_png_bytes(raw_bytes), revised
            except urllib.error.HTTPError as error:
                if error.code in _UNSUPPORTED_ENDPOINT_STATUSES:
                    break
                if error.code in (400, 422):
                    continue
                err_body = ""
                try:
                    err_body = error.read(2048).decode("utf-8", errors="replace")
                except Exception:
                    pass
                raise ImageGenerationError(_sanitize_error_status(error.code, err_body)) from error
            except ImageGenerationError:
                raise
            except Exception as error:
                raise ImageGenerationError(tr("参考图编辑请求未完成，未改用纯文字生图。")) from error

        # Some relays only accept image inputs through the chat endpoint.
        content = [{"type": "text", "text": edit_prompt}]
        for name, data in refs:
            url = f"data:{_mime(name)};base64," + base64.b64encode(data).decode("ascii")
            content.append({"type": "image_url", "image_url": {"url": url}})
        try:
            _, body = _post_json(
                f"{base}/chat/completions", key, {"model": model, "messages": [{"role": "user", "content": content}]},
                timeout=timeout, opener=opener,
            )
            raw_bytes, revised = _extract_chat_image_result(body, timeout=timeout, opener=opener)
            return ensure_png_bytes(raw_bytes), revised
        except urllib.error.HTTPError as error:
            raise ImageGenerationError(tr("参考图生图未成功（HTTP {value1}），未改用纯文字生图。", value1=error.code)) from error
        except ImageGenerationError:
            raise
        except Exception as error:
            raise ImageGenerationError(tr("参考图请求未完成，未改用纯文字生图。")) from error

    payload = {"model": model, "prompt": text, "size": clean_size}
    images_url = f"{base}/images/generations"

    last_error: ImageGenerationError | None = None
    fallback_to_chat = False
    for attempt in range(max(0, retries) + 1):
        try:
            _, body = _post_json(images_url, key, payload, timeout=timeout, opener=opener)
            raw_bytes, revised = _extract_images_api_result(body, timeout=timeout, opener=opener)
            return ensure_png_bytes(raw_bytes), revised
        except urllib.error.HTTPError as error:
            err_body = ""
            try:
                err_body = error.read(2048).decode("utf-8", errors="replace")
            except Exception:
                pass
            if error.code in _UNSUPPORTED_ENDPOINT_STATUSES:
                fallback_to_chat = True
                last_error = ImageGenerationError(_sanitize_error_status(error.code, err_body))
                break
            last_error = ImageGenerationError(_sanitize_error_status(error.code, err_body))
            if error.code in _TRANSIENT_STATUSES and attempt < retries:
                sleeper(1.0)
                continue
            break
        except ImageGenerationError as error:
            last_error = error
            break
        except Exception as error:
            if "Timeout" in type(error).__name__ or isinstance(error, TimeoutError):
                last_error = ImageGenerationError(tr("生图请求超时，请稍后重试。"))
            else:
                last_error = ImageGenerationError(_sanitize_error_status(None))
            if attempt < retries:
                sleeper(1.0)
                continue
            break

    if fallback_to_chat:
        chat_url = f"{base}/chat/completions"
        try:
            _, body = _post_json(
                chat_url,
                key,
                {
                    "model": model,
                    "messages": [{"role": "user", "content": text}],
                },
                timeout=timeout,
                opener=opener,
            )
            raw_bytes, revised = _extract_chat_image_result(body, timeout=timeout, opener=opener)
            return ensure_png_bytes(raw_bytes), revised
        except ImageGenerationError as error:
            raise error
        except urllib.error.HTTPError as error:
            raise ImageGenerationError(_sanitize_error_status(error.code)) from error
        except Exception as error:
            raise (last_error or ImageGenerationError(_sanitize_error_status(None))) from error

    raise last_error or ImageGenerationError(_sanitize_error_status(None))


def save_figure_png(png_bytes: bytes, figures_dir: Path) -> tuple[str, Path]:
    """Persist PNG bytes into figures_dir as <md5>.png and return (figure_id, path)."""
    valid = ensure_png_bytes(png_bytes)
    figures_dir = Path(figures_dir)
    figures_dir.mkdir(parents=True, exist_ok=True)
    figure_id = f"{hashlib.md5(valid).hexdigest()}.png"
    target = figures_dir / figure_id
    if not target.exists():
        fd, temp_name = tempfile.mkstemp(prefix=".figure-", suffix=".png", dir=figures_dir)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(valid)
            os.replace(temp_path, target)
        finally:
            temp_path.unlink(missing_ok=True)
    return figure_id, target


def _safe_project_figure_name(caption: str, figure_id: str) -> str:
    stem = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (caption or "").strip()).strip(" ._")
    if not stem:
        stem = f"generated_{figure_id[:8]}"
    return f"{stem[:48]}_{figure_id[:6]}.png"


def image_generation_tool(
    settings_provider,
    *,
    figures_dir: Path,
    project_files_dir: Path | None = None,
    opener=urllib.request.urlopen,
    sleeper=time.sleep,
):
    """Create a Deep Agents tool that generates images and returns firefly-figure markdown."""

    @tool("generate_image")
    def generate_image(
        prompt: str,
        size: str = "1024x1024",
        caption: str = "",
        save_to_project: bool = False,
        subject: str = "",
    ) -> str:
        """根据画面描述生成真实图像并返回可内联显示的 Markdown。

        当用户要求画画、绘图、生成图片、插画、壁纸或概念示意图时必须调用此工具，不要用 ASCII 字符画敷衍。
        参数：
        - prompt: 清晰具体的画面描述（包含主体、风格、光影、构图与细节，可用英文或中文）。画流萤本人时专注写场景、动作、表情、构图与光影，不要擅自编造花朵发夹、纯绿瞳等违背设定的特征。
        - size: 画幅尺寸，支持 1024x1024（默认方形）、1536x1024（横版）、1024x1536（竖版）。
        - caption: 简短中文图注（用于 Markdown 标题展示）。
        - save_to_project: 仅写作模式下设为 true 可同步一份 PNG 到当前项目 figures/ 目录。
        - subject: 绘制流萤本人或自拍时传 "firefly"，会自动注入流萤官方外貌设定锚点并在存在本地参考图时自动携带参考图。

        返回 JSON 中的 markdown 字段包含 `![图注](firefly-figure://...)`，
        生成成功后必须在最终回复正文中原样嵌入该 markdown 语法以便用户直接看到图片。
        """
        try:
            settings = settings_provider() if callable(settings_provider) else settings_provider
        except Exception as error:
            logger.warning("Image model settings read failed (%s)", type(error).__name__)
            message = str(error) if isinstance(error, ImageGenerationError) else (
                tr("读取生图模型配置失败（{value1}），请检查生图模型设置。", value1=type(error).__name__)
            )
            return json.dumps({"ok": False, "error": message}, ensure_ascii=False)
        if not settings:
            return json.dumps({
                "ok": False,
                "error": tr("尚未配置生图模型。请前往「设置 → 模型服务 → 编辑提供商 → 模型与高级设置 → 生图模型」选择一个生图模型（例如 gpt-image-2）。"),
            }, ensure_ascii=False)
        effective_prompt = enhance_character_prompt(prompt, caption, subject=subject)
        ref_images: list[tuple[str, bytes]] = []
        if _is_firefly_character_prompt(prompt, caption, subject=subject):
            for ref_path in _find_firefly_references(figures_dir):
                try:
                    ref_images.append((ref_path.name, ref_path.read_bytes()))
                except OSError:
                    continue
            if not ref_images:
                return json.dumps({"ok": False, "error": tr("找不到可读取的流萤参考图，请将立绘保存为 character_ref/firefly_face.png。")}, ensure_ascii=False)
        try:
            png_bytes, revised = generate_image_bytes(
                effective_prompt,
                settings=settings,
                size=size,
                opener=opener,
                sleeper=sleeper,
                reference_images=ref_images or None,
            )
            figure_id, _ = save_figure_png(png_bytes, figures_dir)
        except ImageGenerationError as error:
            return json.dumps({"ok": False, "error": str(error), "model": settings.get("FIREFLY_MODEL", "")}, ensure_ascii=False)
        except Exception as error:
            logger.warning("Image generation failed (%s)", type(error).__name__)
            return json.dumps({
                "ok": False,
                "error": tr("生图请求未完成（{value1}），请检查生图模型设置或网络。", value1=type(error).__name__),
            }, ensure_ascii=False)

        alt = re.sub(r"[\[\]\r\n]+", " ", (caption or tr("生成图像")).strip()).strip() or tr("生成图像")
        markdown = f"![{alt}](firefly-figure://{figure_id})"
        payload = {
            "ok": True,
            "figure_id": figure_id,
            "markdown": markdown,
            "model": settings.get("FIREFLY_MODEL", ""),
            "size": normalize_size(size),
        }
        if revised:
            payload["revised_prompt"] = revised
        if save_to_project and project_files_dir is not None:
            try:
                out_dir = Path(project_files_dir) / "figures"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_file = out_dir / _safe_project_figure_name(alt, figure_id)
                out_file.write_bytes(png_bytes)
                payload["project_path"] = f"figures/{out_file.name}"
            except OSError:
                pass
        return json.dumps(payload, ensure_ascii=False)

    return generate_image
