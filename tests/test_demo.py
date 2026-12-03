"""Public read-only demo (PODVAULT_DEMO): nothing can be changed, nothing leaves the server, the library is browsable."""

import re
from unittest.mock import patch

import pytest
import requests
from fastapi.testclient import TestClient

from conftest import csrf_data

from podvault import cli, config, services
from podvault.web.app import app
from podvault.web.login import router as login_router
from podvault.web.routes import router as routes_router

EPISODES = [
    {'id': 'https://example.com/?p=1', 'title': 'Episode One', 'published': '2024-01-01',
     'link_direct': 'https://cdn.example.com/one.mp3'},
    {'id': 'ep-2', 'title': 'Not Downloaded', 'published': '2024-01-08'},
]
# From the routers themselves: newer FastAPI wraps included routers, so app.routes doesn't list their routes
POST_ROUTES = sorted({r.path for r in [*app.routes, *routes_router.routes, *login_router.routes]
                      if 'POST' in (getattr(r, 'methods', None) or ())})


@pytest.fixture
def library(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=EPISODES)
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_episode('test_podcast', 'https://example.com/?p=1')
    return isolated_env


@pytest.fixture
def demo(library, monkeypatch):
    monkeypatch.setattr(config, 'DEMO', True)
    return TestClient(app, follow_redirects=False)


def _fill(path):
    return re.sub(r'\{[^}]+\}', 'test_podcast', path)


def test_there_are_post_routes_to_check():
    assert len(POST_ROUTES) > 20  # the parametrization below found the app's routes


@pytest.mark.parametrize('path', POST_ROUTES)
def test_every_post_route_is_refused_even_with_a_valid_csrf_token(demo, path):
    resp = demo.post(_fill(path), data=csrf_data(demo), headers={'Sec-Fetch-Site': 'same-origin'})
    assert resp.status_code == 403
    assert b'read-only demo' in resp.content


@pytest.mark.parametrize('method', ['PUT', 'DELETE', 'PATCH', 'OPTIONS'])
def test_other_methods_are_refused(demo, method):
    assert demo.request(method, '/podcasts').status_code == 403


def test_nothing_changed_after_a_refused_remove(demo):
    demo.post('/podcasts/test_podcast/remove', data={'delete_files': 'true'})
    assert services.get_podcast_info('test_podcast') is not None


def test_own_feed_is_visible_but_its_audio_is_not_served(demo):
    feed = demo.get('/podcasts/test_podcast/feed.xml')
    assert feed.status_code == 200
    audio_url = re.search(r'url="https?://[^"]+(/podcasts/test_podcast/feed/audio[^"]*)"', feed.text).group(1)
    assert demo.get(audio_url.replace('&amp;', '&')).status_code == 403
    assert demo.get('/podcasts/test_podcast/feed/audio/?id=ep-2').status_code == 403


def test_web_player_audio_still_plays(demo):
    resp = demo.get('/podcasts/test_podcast/episodes/https://example.com/?p=1/audio'.replace('?', '%3F'))
    assert resp.status_code == 200


def test_pages_render_without_contacting_any_server(demo):
    def offline(*args, **kwargs):
        raise AssertionError(f'demo made a network request: {args[:2]}')
    with patch.object(requests, 'get', offline), patch.object(requests, 'post', offline), \
            patch.object(requests.Session, 'request', offline):
        for path in ['/', '/?find=serial', '/podcasts/test_podcast', '/podcasts/test_podcast/episodes/ep-2',
                     '/search?q=Episode', '/schedule', '/activity', '/queue', '/storage', '/settings',
                     '/podcasts/test_podcast/feed.xml', '/feeds.opml', '/export/opml']:
            resp = demo.get(path)
            assert resp.status_code == 200, path


def test_pages_show_the_banner_and_noindex(demo):
    resp = demo.get('/')
    assert resp.headers['x-robots-tag'] == 'noindex, nofollow'
    assert '<body class="demo">' in resp.text
    assert 'Read-only demo.' in resp.text


def test_without_demo_mode_nothing_changes(library, monkeypatch):
    monkeypatch.setattr(config, 'DEMO', False)
    client = TestClient(app, follow_redirects=False)
    resp = client.get('/')
    assert 'x-robots-tag' not in resp.headers
    assert 'Read-only demo.' not in resp.text and '<body>' in resp.text
    assert client.post('/verify', data=csrf_data(client)).status_code == 303


@pytest.mark.parametrize('demo_mode, starts', [(True, False), (False, True)])
def test_serve_starts_the_scheduler_only_outside_demo_mode(isolated_env, monkeypatch, demo_mode, starts):
    monkeypatch.setattr(config, 'DEMO', demo_mode)
    with patch('podvault.scheduler.start_scheduler') as start, patch('uvicorn.run'):
        cli.serve()
    assert start.called is starts
