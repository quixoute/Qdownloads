"""URL validation and filename sanitising."""
from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
from urllib.parse import urlsplit


class InvalidURL(ValueError):
    pass


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    return address.is_global


def _host_is_private(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        raise InvalidURL("Host could not be resolved") from exc
    addresses = {item[4][0] for item in infos}
    return not addresses or any(not _is_public_address(address) for address in addresses)


def validate_url(url: str, allowed_domains: list[str] | None = None, resolve: bool = True) -> str:
    value = (url or "").strip()
    if not value or len(value) > 2048:
        raise InvalidURL("URL is empty or too long")
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").rstrip(".").lower()
        _ = parsed.port
    except ValueError as exc:
        raise InvalidURL("Malformed URL") from exc
    if parsed.scheme.lower() not in ("http", "https"):
        raise InvalidURL("Only http and https URLs are allowed")
    if not host or parsed.username is not None or parsed.password is not None:
        raise InvalidURL("URL must have a hostname and cannot contain credentials")
    if "\\\\" in value or any(ord(char) < 32 for char in value):
        raise InvalidURL("Control characters are not allowed")
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidURL("Invalid hostname") from exc
    if allowed_domains:
        try:
            domains = [d.strip().lower().rstrip(".").encode("idna").decode("ascii") for d in allowed_domains]
        except UnicodeError as exc:
            raise InvalidURL("Invalid configured allowlist domain") from exc
        if not any(ascii_host == domain or ascii_host.endswith("." + domain) for domain in domains):
            raise InvalidURL("Domain is not in the allowed list")
    if ascii_host == "localhost" or ascii_host.endswith((".local", ".internal", ".localhost")):
        raise InvalidURL("Private or local addresses are not allowed")
    try:
        ipaddress.ip_address(ascii_host)
        is_ip = True
    except ValueError:
        is_ip = False
    if not is_ip:
        labels = ascii_host.split(".")
        if any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
               or re.fullmatch(r"[a-z0-9-]+", label) is None for label in labels):
            raise InvalidURL("Invalid hostname")
    if is_ip:
        if not _is_public_address(ascii_host):
            raise InvalidURL("Private or local addresses are not allowed")
    elif resolve and _host_is_private(ascii_host):
        raise InvalidURL("Private or local addresses are not allowed")
    return value


_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def safe_filename(name: str, max_len: int = 120) -> str:
    name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    name = name.replace("/", " ").replace("\\", " ")
    name = _UNSAFE.sub("", name)
    name = re.sub(r"\s+", " ", name).strip(" .-")
    name = name[:max_len].strip(" .-")
    return name or "download"
