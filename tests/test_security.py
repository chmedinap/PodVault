"""Cross-site form posts are refused, every response carries the anti-framing headers, and internal feed URLs are refused."""

import pytest
from fastapi.testclient import TestClient

from podvault import config
from podvault.validation import validate_feed_url
from podvault.web.app import app


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Site': 'cross-site'},
    {'Sec-Fetch-Site': 'same-site'},  # another app on the same host, different port
    {'Origin': 'https://evil.example.com'},  # older browser without Sec-Fetch-Site
    {'Origin': 'null'},
])
def test_cross_site_post_is_refused_even_without_login(isolated_env, headers):
    resp = TestClient(app).post('/podcasts', data={'feed_url': 'https://example.com/f.xml'}, headers=headers)
    assert resp.status_code == 403
    assert resp.headers['x-frame-options'] == 'DENY'


@pytest.mark.parametrize('headers', [
    {'Sec-Fetch-Site': 'same-origin'},
    {'Origin': 'http://testserver'},
    {},  # curl / scripts send neither header
])
def test_same_origin_and_non_browser_posts_pass(isolated_env, headers):
    resp = TestClient(app, follow_redirects=False).post('/verify', headers=headers)
    assert resp.status_code == 303


def test_cross_site_get_still_works(isolated_env):
    # Links from other sites (and podcast apps fetching feeds) must keep working
    assert TestClient(app).get('/healthz', headers={'Sec-Fetch-Site': 'cross-site'}).status_code == 200


def test_every_response_has_security_headers(isolated_env):
    resp = TestClient(app).get('/healthz')
    assert resp.headers['x-frame-options'] == 'DENY'
    assert resp.headers['x-content-type-options'] == 'nosniff'


@pytest.mark.parametrize('url', [
    'http://127.0.0.1:8000/feed.xml', 'http://localhost/f', 'http://[::1]/f', 'http://169.254.169.254/latest',
    'http://192.168.1.10/feed.xml', 'http://10.0.0.5/f', 'http://2130706433/', 'http://0x7f.1/',
])
def test_internal_feed_urls_are_refused(url, monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    is_valid, error = validate_feed_url(url)
    assert not is_valid
    assert 'PODVAULT_ALLOW_PRIVATE_FEEDS' in error


def test_internal_feed_urls_allowed_when_opted_in(monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', True)
    assert validate_feed_url('http://192.168.1.10/feed.xml')[0]


def test_public_feed_urls_still_pass(monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    assert validate_feed_url('https://feeds.example.com/show.xml')[0]
    assert validate_feed_url('http://nas.local/feed.xml')[0]  # DNS names aren't resolved (see shortcut note)
