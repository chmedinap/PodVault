"""Cross-site form posts are refused, every response carries the anti-framing headers, and internal feed URLs are refused."""

from unittest.mock import MagicMock

import pytest
import requests
from fastapi.testclient import TestClient

from conftest import csrf_data

from podvault import config
from podvault.data import collection
from podvault.data.collection import fetch_rss
from podvault.download.downloader import _get_external
from podvault.validation import BlockedAddress, validate_feed_url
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
    client = TestClient(app, follow_redirects=False)
    data = csrf_data(client) if headers else None  # a browser sends its form's token; curl has none and needs none
    resp = client.post('/verify', headers=headers, data=data)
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
    assert validate_feed_url('http://nas.local/feed.xml')[0]  # names are resolved when fetching, below


@pytest.mark.parametrize('addresses, refused', [
    (['93.184.216.34'], False),
    (['192.168.1.10'], True),
    (['93.184.216.34', '127.0.0.1'], True),   # one internal address is enough
    (['fe80::1%en0'], True),
    (['64:ff9b::5db8:d822'], False),          # a public IPv4 address seen from an IPv6-only network
    (['64:ff9b::c0a8:10a'], True),            # 192.168.1.10 the same way
])
def test_names_that_resolve_to_internal_addresses_are_not_fetched(addresses, refused, monkeypatch):
    monkeypatch.undo()  # conftest switches the lookup off
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    monkeypatch.setattr('socket.getaddrinfo', lambda *a, **k: [(0, 0, 0, '', (ip, 0)) for ip in addresses])
    get = MagicMock(return_value=MagicMock(is_redirect=False, content=b'<rss/>'))
    monkeypatch.setattr('requests.get', get)

    for fetch in (lambda: fetch_rss('https://sneaky.example.com/feed.xml'),
                  lambda: _get_external('https://sneaky.example.com/ep.mp3')):
        get.reset_mock()
        try:
            fetch()
        except BlockedAddress:
            pass
        assert get.called != refused
        collection._rss_cache.clear()

    if refused:
        assert 'PODVAULT_ALLOW_PRIVATE_FEEDS' in fetch_rss('https://sneaky.example.com/feed.xml')[1]
        monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', True)
        assert fetch_rss('https://sneaky.example.com/feed.xml')[0] == b'<rss/>'
        collection._rss_cache.clear()


def test_a_feed_redirect_to_an_internal_address_is_not_followed(monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    asked = []

    def send(self, request, **kwargs):  # every real request ends up here
        asked.append(request.url)
        response = requests.Response()
        response.status_code, response.url, response.request = 302, request.url, request
        response.headers['Location'] = '/moved' if len(asked) == 1 else 'http://192.168.1.1/admin'
        response.raw = MagicMock()
        return response

    monkeypatch.setattr('requests.adapters.HTTPAdapter.send', send)
    content, error = fetch_rss('https://feeds.example.com/show.xml')
    assert content is None and '192.168.1.1' in error
    assert asked == ['https://feeds.example.com/show.xml', 'https://feeds.example.com/moved']


# --- Allowed hosts (DNS rebinding) ---

@pytest.mark.parametrize('host', [
    '192.168.1.5:8000', '10.0.0.2', '[::1]:8000', '[fe80::1]', 'localhost:8000', 'nas', 'nas.local',
    'podvault.lan', 'box.home.arpa', 'pv.internal', 'testserver', 'NAS.LOCAL.',
])
def test_local_hosts_are_allowed_by_default(isolated_env, monkeypatch, host):
    monkeypatch.setattr(config, 'ALLOWED_HOSTS', [])
    monkeypatch.setattr(config, 'BASE_URL', None)
    assert TestClient(app).get('/healthz', headers={'Host': host}).status_code == 200


@pytest.mark.parametrize('host', ['evil.example.com', 'evil.example.com:8000', 'rebind.attacker.net.', 'nas.local.evil.com'])
def test_public_domain_hosts_are_refused_and_explained(isolated_env, monkeypatch, host):
    monkeypatch.setattr(config, 'ALLOWED_HOSTS', [])
    monkeypatch.setattr(config, 'BASE_URL', None)
    resp = TestClient(app).get('/', headers={'Host': host})
    assert resp.status_code == 400
    assert 'PODVAULT_ALLOWED_HOSTS' in resp.text
    assert resp.headers['content-type'].startswith('text/plain')  # the echoed host is never rendered as HTML
    assert resp.headers['x-frame-options'] == 'DENY'


def test_rebinding_attack_is_refused_even_though_it_looks_same_origin(isolated_env, monkeypatch):
    # After DNS rebinding the browser thinks the attacker's page is same-origin with PodVault
    monkeypatch.setattr(config, 'ALLOWED_HOSTS', [])
    monkeypatch.setattr(config, 'BASE_URL', None)
    resp = TestClient(app).post('/podcasts', data={'feed_url': 'https://example.com/f.xml'},
                                headers={'Host': 'rebind.attacker.net', 'Sec-Fetch-Site': 'same-origin'})
    assert resp.status_code == 400


def test_allowed_hosts_and_base_url_add_names(isolated_env, monkeypatch):
    monkeypatch.setattr(config, 'ALLOWED_HOSTS', ['podvault.example.com'])
    monkeypatch.setattr(config, 'BASE_URL', 'https://pv.mydomain.org/podvault')
    client = TestClient(app)
    assert client.get('/healthz', headers={'Host': 'podvault.example.com:443'}).status_code == 200
    assert client.get('/healthz', headers={'Host': 'PV.mydomain.org'}).status_code == 200
    assert client.get('/healthz', headers={'Host': 'other.example.com'}).status_code == 400


def test_allowed_hosts_star_turns_the_check_off(isolated_env, monkeypatch):
    monkeypatch.setattr(config, 'ALLOWED_HOSTS', ['*'])
    assert TestClient(app).get('/healthz', headers={'Host': 'anything.example.com'}).status_code == 200


def test_allowed_hosts_env_parsing(monkeypatch):
    import importlib
    monkeypatch.setenv('PODVAULT_ALLOWED_HOSTS', ' PodVault.Example.com , ,other.org. ')
    reloaded = importlib.reload(config)
    try:
        assert reloaded.ALLOWED_HOSTS == ['podvault.example.com', 'other.org']
    finally:
        monkeypatch.delenv('PODVAULT_ALLOWED_HOSTS')
        importlib.reload(config)
