"""Content-Security-Policy: only PodVault's own scripts run, each carrying this response's nonce."""

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from podvault import config, services
from podvault.web.app import app

TEMPLATES = Path(__file__).resolve().parent.parent / 'podvault' / 'web' / 'templates'
PAGES = ['/', '/podcasts/test_podcast', '/podcasts/test_podcast/episodes/ep-1', '/search?q=Episode',
         '/schedule', '/activity', '/queue', '/storage', '/settings']


@pytest.fixture
def library(isolated_env, feed_df_factory, mock_download):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_episode('test_podcast', 'ep-1')
    return isolated_env


def _nonce(resp):
    csp = resp.headers['content-security-policy']
    assert "'unsafe-inline'" not in csp.split('script-src')[1].split(';')[0]  # inline scripts need the nonce
    return re.search(r"script-src 'nonce-([^']+)'", csp).group(1)


@pytest.mark.parametrize('path', PAGES)
def test_every_script_on_every_page_carries_this_responses_nonce(library, path):
    resp = TestClient(app).get(path)
    assert resp.status_code == 200
    nonce = _nonce(resp)
    scripts = re.findall(r'<script\b[^>]*>', resp.text)
    assert scripts and all(f'nonce="{nonce}"' in tag for tag in scripts)


def test_login_page_scripts_carry_the_nonce(isolated_env, monkeypatch):
    monkeypatch.setattr(config, 'WEB_USERNAME', 'admin')
    monkeypatch.setattr(config, 'WEB_PASSWORD', 'secret')
    resp = TestClient(app).get('/login')
    nonce = _nonce(resp)
    assert all(f'nonce="{nonce}"' in tag for tag in re.findall(r'<script\b[^>]*>', resp.text))


def test_each_response_gets_a_new_nonce(isolated_env):
    client = TestClient(app)
    assert _nonce(client.get('/healthz')) != _nonce(client.get('/healthz'))


def test_policy_blocks_framing_plugins_and_base_tags(isolated_env):
    csp = TestClient(app).get('/healthz').headers['content-security-policy']
    for directive in ["default-src 'self'", "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'",
                      "form-action 'self'", "media-src 'self'", "connect-src 'self'"]:
        assert directive in csp


@pytest.mark.parametrize('path', ['/docs', '/redoc'])
def test_fastapis_api_pages_keep_their_cdn_scripts(isolated_env, path):
    resp = TestClient(app).get(path)
    assert resp.status_code == 200 and 'content-security-policy' not in resp.headers


def test_no_template_uses_inline_event_handlers_or_unnonced_scripts():
    for template in TEMPLATES.glob('*.html'):
        text = template.read_text(encoding='utf-8')
        assert not re.search(r'\son[a-z]+\s*=\s*["\']', text), f'{template.name}: inline handler (blocked by the CSP)'
        for tag in re.findall(r'<script\b[^>]*>', text):
            assert 'nonce="{{ csp_nonce() }}"' in tag, f'{template.name}: {tag} has no nonce'
