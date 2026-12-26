"""Behind an HTTPS proxy the app sees http; absolute static URLs would be blocked as mixed content,
so every static asset link must be a relative path."""
import re


def hrefs(html):
    return re.findall(r'(?:href|src)="([^"]*static/[^"]*)"', html)


def test_admin_assets_are_relative_paths(client):
    links = hrefs(client.get("/admin/login").text)
    assert any(l.endswith("admin.css") for l in links)
    assert all(l.startswith("/static/") for l in links), links


def test_public_page_assets_are_relative_paths(client):
    links = hrefs(client.get("/").text)
    assert links and all(l.startswith("/static/") for l in links), links
