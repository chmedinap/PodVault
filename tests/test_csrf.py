"""
CSRF tokens (web/security.py): browsers get a signed token in a cookie and
must send it back with every non-GET request; scripts and curl don't need one.
"""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from conftest import csrf_data
from podvault.web import security
from podvault.web.app import app

BROWSER = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15'}


def test_first_page_view_issues_an_httponly_samesite_cookie_once(isolated_env):
    client = TestClient(app)
    first = client.get('/healthz').headers.get('set-cookie', '')
    assert first.startswith('podvault_csrf=') and 'HttpOnly' in first and 'SameSite=Lax' in first
    assert 'Secure' not in first  # plain HTTP
    assert 'set-cookie' not in client.get('/healthz').headers  # valid cookie: not re-issued


def test_cookie_is_secure_behind_https_proxy(isolated_env):
    resp = TestClient(app).get('/healthz', headers={'X-Forwarded-Proto': 'https'})
    assert 'Secure' in resp.headers['set-cookie']


@pytest.mark.parametrize('token', [None, '', 'wrong'])
def test_browser_post_without_the_right_token_is_refused(isolated_env, token):
    client = TestClient(app, follow_redirects=False)
    client.get('/healthz')
    data = {} if token is None else {'csrf_token': token}
    resp = client.post('/verify', data=data, headers=BROWSER)
    assert resp.status_code == 403
    assert resp.headers['content-type'].startswith('text/plain')
    assert 'reload the page' in resp.text


def test_browser_post_with_the_token_passes(isolated_env):
    client = TestClient(app, follow_redirects=False)
    assert client.post('/verify', data=csrf_data(client), headers=BROWSER).status_code == 303


def test_token_in_header_works_for_fetch(isolated_env):
    client = TestClient(app, follow_redirects=False)
    token = csrf_data(client)['csrf_token']
    resp = client.post('/jobs/does-not-exist/cancel', headers={**BROWSER, 'X-CSRF-Token': token})
    assert resp.status_code != 403


def test_cookie_planted_by_another_app_is_not_accepted(isolated_env):
    # Cookies aren't isolated by port: another app on this host could set podvault_csrf to a value it knows
    client = TestClient(app, follow_redirects=False)
    client.cookies.set('podvault_csrf', 'attacker-chosen')
    resp = client.post('/verify', data={'csrf_token': 'attacker-chosen'}, headers=BROWSER)
    assert resp.status_code == 403


def test_after_a_restart_the_old_token_is_refused_and_a_new_one_issued(isolated_env):
    client = TestClient(app, follow_redirects=False)
    stale = csrf_data(client)
    with patch.object(security, '_CSRF_KEY', b'k' * 32):  # what a restart does
        resp = client.post('/verify', data=stale, headers=BROWSER)
        assert resp.status_code == 403
        assert 'podvault_csrf=' in resp.headers['set-cookie']  # reloading the page gets a working token
        assert client.post('/verify', data=csrf_data(client), headers=BROWSER).status_code == 303


def test_curl_and_scripts_need_no_token(isolated_env):
    resp = TestClient(app, follow_redirects=False).post('/verify', headers={'User-Agent': 'curl/8.7.1'})
    assert resp.status_code == 303


def test_multipart_upload_carries_the_token_and_still_gets_its_file(isolated_env):
    client = TestClient(app, follow_redirects=False)
    opml = (b'<?xml version="1.0"?><opml version="2.0"><body>'
            b'<outline type="rss" text="X" xmlUrl="https://example.com/x.xml"/></body></opml>')
    with patch('podvault.web.routes.get_job_runner') as runner:
        runner.return_value.submit.return_value = 'job-1'
        resp = client.post('/import/opml', data=csrf_data(client), headers=BROWSER,
                           files={'opml_file': ('subs.opml', opml, 'text/x-opml')})
    assert resp.status_code == 303
    assert runner.return_value.submit.called  # the route read the uploaded file and queued the import


# --- Every form and fetch carries the token (T4) ---

import re
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parent.parent / 'podvault' / 'web' / 'templates'
FORM_TAG = re.compile(r'<form\b[^>]*>', re.S)


def _forms():
    for template in sorted(TEMPLATES.glob('*.html')):
        text = template.read_text(encoding='utf-8')
        for match in FORM_TAG.finditer(text):
            yield template.name, match.group(0), text[match.end():match.end() + 20]


def test_every_post_form_carries_the_token_and_no_get_form_does():
    post_forms = 0
    for name, tag, after in _forms():
        if re.search(r'method="post"', tag, re.I):
            post_forms += 1
            assert after.startswith('{{ csrf_field() }}'), f"{name}: POST form without the CSRF field: {tag[:80]}"
        else:
            # A GET form would put the token in the URL (history, logs, Referer)
            assert 'csrf_field' not in after, f"{name}: GET form must not carry the token"
    assert post_forms >= 26


def test_every_background_post_sends_the_token_header():
    for template in TEMPLATES.glob('*.html'):
        for call in re.findall(r"fetch\([^;]*?method: 'POST'[^;]*?\)", template.read_text(encoding='utf-8')):
            assert 'podvaultCsrfHeaders()' in call, f"{template.name}: fetch POST without the token: {call[:80]}"


@pytest.mark.parametrize('path', ['/', '/queue', '/storage', '/schedule', '/settings', '/podcasts/test_podcast',
                                  '/podcasts/test_podcast/episodes/ep-1'])
def test_rendered_pages_carry_this_browsers_token(isolated_env, feed_df_factory, path):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        from podvault import services
        assert services.add_feed('https://example.com/test_podcast.xml').success
    client = TestClient(app)
    token = csrf_data(client)['csrf_token']
    html = client.get(path).text
    assert f'<meta name="csrf-token" content="{token}">' in html
    for field in re.findall(r'<input type="hidden" name="csrf_token" value="([^"]*)">', html):
        assert field == token


def test_login_page_form_carries_the_token(isolated_env, monkeypatch):
    from podvault import config
    monkeypatch.setattr(config, 'WEB_USERNAME', 'admin')
    monkeypatch.setattr(config, 'WEB_PASSWORD', 'pw')
    client = TestClient(app)
    token = csrf_data(client)['csrf_token']
    assert f'name="csrf_token" value="{token}"' in client.get('/login').text


def _all_routes(routes):
    """Every route, also inside included routers (newer FastAPI wraps them in an _IncludedRouter)."""
    for route in routes:
        if getattr(route, 'methods', None):
            yield route
        inner = getattr(route, 'original_router', None) or getattr(route, 'router', None)
        if inner is not None and hasattr(inner, 'routes'):
            yield from _all_routes(inner.routes)


def test_every_post_route_refuses_a_browser_without_the_token(isolated_env):
    client = TestClient(app, follow_redirects=False)
    client.get('/healthz')  # the browser has its cookie, but the request doesn't carry the token
    post_routes = sorted({r.path for r in _all_routes(app.routes) if 'POST' in r.methods})
    assert len(post_routes) >= 20
    for path in post_routes:
        url = re.sub(r'\{[^}]+\}', 'x', path)
        assert client.post(url, headers=BROWSER).status_code == 403, path
