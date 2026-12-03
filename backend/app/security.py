"""URL validation and filename sanitising. Pure stdlib so it is easy to test."""
from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
from urllib.parse import urlparse


class InvalidURL(ValueError):
    pass


def _host_is_private(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise InvalidURL("Host could not be resolved")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return True
    return False


def validate_url(url: str, allowed_domains: list[str] | None = None, resolve: bool = True) -> str:
    url = (url or "").strip()
    if not url or len(url) > 2048:
        raise InvalidURL("URL is empty or too long")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise InvalidURL("Only http and https URLs are allowed")
    host = (parsed.hostname or "").lower()
    if not host:
        raise InvalidURL("URL has no host")
    if parsed.username or parsed.password:
        raise InvalidURL("URLs with credentials are not allowed")
    if allowed_domains:
        if not any(host == d or host.endswith("." + d) for d in allowed_domains):
            raise InvalidURL("Domain is not in the allowed list")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise InvalidURL("Private or local addresses are not allowed")
    else:
        if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
            raise InvalidURL("Private or local addresses are not allowed")
        if resolve and _host_is_private(host):
            raise InvalidURL("Private or local addresses are not allowed")
    return url


_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def safe_filename(name: str, max_len: int = 120) -> str:
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    name = name.replace("/", " ").replace("\\", " ")
    name = _UNSAFE.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .-")
    name = name[:max_len].strip(" .-")
    return name or "download"