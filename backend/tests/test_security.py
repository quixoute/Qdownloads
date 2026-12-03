import socket

import pytest

from app.security import InvalidURL, safe_filename, validate_url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/x",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "",
        "http://127.0.0.1/a",
        "http://10.0.0.5/v",
        "http://localhost:8000/",
        "http://user:pw@example.com/",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://example.com:invalid/",
        "http://example.com\\n.evil/",
    ],
)
def test_rejects_unsafe_urls(url):
    with pytest.raises(InvalidURL):
        validate_url(url, resolve=False)


def test_accepts_public_https_without_dns_lookup():
    url = " https://www.youtube.com/watch?v=abc "
    assert validate_url(url, resolve=False) == url.strip()


def test_allowlist_matches_subdomains_but_not_suffix_attacks():
    validate_url("https://m.youtube.com/x", ["youtube.com"], resolve=False)
    with pytest.raises(InvalidURL):
        validate_url("https://youtube.com.evil.test/x", ["youtube.com"], resolve=False)


def test_dns_resolution_rejects_mixed_public_and_private_answers(monkeypatch):
    answers = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
    ]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: answers)
    with pytest.raises(InvalidURL):
        validate_url("https://example.test/video", resolve=True)


def test_dns_resolution_rejects_unresolvable_hosts(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(InvalidURL):
        validate_url("https://example.test/video", resolve=True)


def test_safe_filename():
    assert safe_filename("../../etc/passwd") == "etc passwd"
    assert safe_filename('Héllo: "World" <3>?') == "Hello World 3"
    assert safe_filename("..\\..\\windows\\system32") == "windows system32"
    assert safe_filename("...") == "download"
    assert len(safe_filename("a" * 500)) == 120
