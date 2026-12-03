import pytest

from app.security import InvalidURL, safe_filename, validate_url


@pytest.mark.parametrize("url", ["ftp://example.com/x", "file:///etc/passwd", "javascript:alert(1)", "", "http://127.0.0.1/a",
                                 "http://10.0.0.5/v", "http://localhost:8000/", "http://user:pw@example.com/"])
def test_rejects_unsafe_urls(url):
    with pytest.raises(InvalidURL):
        validate_url(url, resolve=False)


def test_accepts_public_https():
    assert validate_url(" https://www.youtube.com/watch?v=abc ", resolve=False) == "https://www.youtube.com/watch?v=abc"


def test_allowlist():
    validate_url("https://m.youtube.com/x", ["youtube.com"], resolve=False)
    with pytest.raises(InvalidURL):
        validate_url("https://evil.com/x", ["youtube.com"], resolve=False)


def test_safe_filename():
    assert safe_filename("../../etc/passwd") == "etc passwd"
    assert safe_filename('Héllo: "World" <3>?') == "Hello World 3"
    assert safe_filename("...") == "download"
    assert len(safe_filename("a" * 500)) == 120