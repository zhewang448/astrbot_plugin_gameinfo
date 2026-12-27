import socket
from pathlib import Path

import pytest

from gameinfo_utils import UnsafeUrlError, build_cache_path, validate_public_http_url


def resolver_for(*addresses):
    def resolve(_host, port, *_args, **_kwargs):
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (address, port),
            )
            for address in addresses
        ]

    return resolve


def test_validate_public_url_accepts_global_address():
    assert (
        validate_public_http_url(
            "HTTPS://Example.COM/path?q=1#fragment",
            resolver=resolver_for("93.184.216.34"),
        )
        == "https://example.com/path?q=1"
    )


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://localhost/admin",
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://user:password@example.com/",
        r"http:\\127.0.0.1\admin",
        "http://example.com/\nadmin",
    ],
)
def test_validate_public_url_rejects_unsafe_targets(url):
    with pytest.raises(UnsafeUrlError):
        validate_public_http_url(url)


def test_validate_public_url_rejects_dns_rebinding_target():
    with pytest.raises(UnsafeUrlError):
        validate_public_http_url(
            "https://public-name.example/",
            resolver=resolver_for("93.184.216.34", "127.0.0.1"),
        )


def test_build_cache_path_never_escapes_base_directory(tmp_path):
    cache_path = build_cache_path(tmp_path, r"..\..\help/../../metadata")

    assert cache_path.parent == Path(tmp_path).resolve()
    assert cache_path.suffix == ".png"
    assert ".." not in cache_path.name


def test_build_cache_path_is_deterministic_and_collision_resistant(tmp_path):
    first = build_cache_path(tmp_path, "钟离")
    second = build_cache_path(tmp_path, "钟离")
    different = build_cache_path(tmp_path, "钟离。")

    assert first == second
    assert first != different
