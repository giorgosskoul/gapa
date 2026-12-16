"""Every page and its main API answer on an empty database."""

import pytest

PAGES = ["/", "/calendar", "/checkin", "/usage", "/digest", "/papers", "/gym", "/expenses"]


@pytest.mark.parametrize("path", PAGES)
def test_pages_load(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "shell.js" in r.text


def test_sidebar_lists_every_page_and_home():
    js = open("src/gapa/static/shell.js").read()
    for path in PAGES:
        assert f"['{path}'," in js
    assert "'Home']" in js and "'Today']" not in js


def test_home_title():
    assert "Welcome, I am GAPA, your personal <em>assistant</em>" in open("src/gapa/static/today.html").read()


@pytest.mark.parametrize("url", ["/api/today", "/api/gym", "/api/expenses", "/api/expenses?kind=week", "/api/papers",
                                 "/api/gym/progress", "/api/status"])
def test_apis_answer_on_an_empty_database(client, url):
    assert client.get(url).status_code == 200


@pytest.mark.parametrize("url", ["/api/expenses?month=2026-13", "/api/expenses?kind=year", "/api/expenses?kind=week&anchor=16/12"])
def test_bad_filters_are_rejected(client, url):
    assert client.get(url).status_code in (400, 422)
