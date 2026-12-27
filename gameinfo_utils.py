import hashlib
import ipaddress
import re
import socket
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit


class UnsafeUrlError(ValueError):
    """Raised when a URL could reach a local or otherwise unsafe resource."""


Resolver = Callable[..., list[tuple]]


def validate_public_http_url(
    url: str,
    resolver: Resolver = socket.getaddrinfo,
) -> str:
    """Validate and normalize a public HTTP(S) URL."""
    if not isinstance(url, str) or not url.strip():
        raise UnsafeUrlError("URL 不能为空")

    candidate = url.strip()
    if "\\" in candidate or any(ord(char) < 32 for char in candidate):
        raise UnsafeUrlError("URL 包含不安全字符")

    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise UnsafeUrlError("仅允许 http 或 https URL")
    if not parsed.hostname:
        raise UnsafeUrlError("URL 缺少有效主机名")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeUrlError("URL 不允许包含用户名或密码")

    hostname = parsed.hostname.rstrip(".").lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise UnsafeUrlError("不允许访问本机地址")

    try:
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("URL 端口无效") from exc

    try:
        addresses = {ipaddress.ip_address(hostname)}
    except ValueError:
        try:
            default_port = 443 if parsed.scheme.lower() == "https" else 80
            records = resolver(hostname, port or default_port)
        except OSError as exc:
            raise UnsafeUrlError("主机名解析失败") from exc
        try:
            addresses = {ipaddress.ip_address(record[4][0]) for record in records}
        except ValueError as exc:
            raise UnsafeUrlError("主机名解析结果无效") from exc

    if not addresses:
        raise UnsafeUrlError("主机名未解析到任何地址")
    if any(not address.is_global for address in addresses):
        raise UnsafeUrlError("不允许访问本机、内网或保留地址")

    normalized_host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = normalized_host if port is None else f"{normalized_host}:{port}"
    return urlunsplit(
        (
            parsed.scheme.lower(),
            netloc,
            parsed.path or "/",
            parsed.query,
            "",
        )
    )


def build_cache_path(base_dir: Path, key: str, suffix: str = ".png") -> Path:
    """Build a deterministic cache path that cannot escape base_dir."""
    base_dir = base_dir.resolve()
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]
    readable = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", key).strip("_")[:32]
    filename = f"{readable + '_' if readable else ''}{digest}{suffix}"
    result = (base_dir / filename).resolve()
    if result.parent != base_dir:
        raise ValueError("缓存路径超出目标目录")
    return result
