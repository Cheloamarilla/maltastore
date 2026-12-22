import pytest

from app.services.products import ProductRuleError, normalize_color, normalize_image_url

DRIVE = "https://drive.google.com/uc?id=AbC_123-x"


@pytest.mark.parametrize("raw,expected", [
    ("https://drive.google.com/file/d/AbC_123-x/view?usp=sharing", DRIVE),
    ("  https://drive.google.com/open?id=AbC_123-x ", DRIVE),
    ("https://drive.google.com/uc?id=AbC_123-x", DRIVE),
    ("https://example.com/a.jpg", "https://example.com/a.jpg"),
    ("http://example.com/a.jpg", "http://example.com/a.jpg"),
    ("", None), ("   ", None), (None, None),
])
def test_normalize_image_url_ok(raw, expected):
    assert normalize_image_url(raw) == expected


@pytest.mark.parametrize("raw", [
    "javascript:alert(1)", "data:image/png;base64,AAAA", "ftp://x.com/a.jpg", "//x.com/a.jpg",
    "example.com/a.jpg", "https://", "https://exa mple.com/a.jpg", "https://x.com/" + "a" * 500,
])
def test_normalize_image_url_rejects(raw):
    with pytest.raises(ProductRuleError):
        normalize_image_url(raw)


def test_url_of_exactly_500_chars_is_accepted():
    url = "https://x.com/" + "a" * 486
    assert len(url) == 500 and normalize_image_url(url) == url


@pytest.mark.parametrize("raw,expected", [("Beige", "BEIGE"), (" beige ", "BEIGE"), ("#a1b2c3", "#a1b2c3"),
                                          ("Azul  Marino", "AZUL  MARINO"), ("", "")])
def test_normalize_color(raw, expected):
    assert normalize_color(raw) == expected
