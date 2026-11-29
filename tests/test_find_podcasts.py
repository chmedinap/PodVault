"""Adding a podcast by searching its name in Apple Podcasts' directory (1.5.0 T12)."""

from unittest.mock import MagicMock, patch

import pytest
import requests
from fastapi.testclient import TestClient

from podvault import config, services

APPLE = {'resultCount': 4, 'results': [
    {'collectionName': 'Planet Money', 'artistName': 'NPR', 'feedUrl': 'https://feeds.npr.org/510289/podcast.xml',
     'artworkUrl100': 'https://is1-ssl.mzstatic.com/pm/100x100.jpg'},
    {'collectionName': 'No Feed Show', 'artistName': 'X'},                                   # no feed URL: skipped
    {'collectionName': 'Sneaky', 'artistName': 'Y', 'feedUrl': 'http://192.168.1.1/feed'},  # private: skipped
    {'collectionName': 'Plain Art', 'artistName': 'Z', 'feedUrl': 'https://ex.com/f.xml',
     'artworkUrl100': 'javascript:alert(1)'},                                                # artwork dropped
]}


def apple(payload=APPLE, fail=None):
    get = MagicMock(side_effect=fail) if fail else MagicMock(return_value=MagicMock(json=lambda: payload, status_code=200))
    return patch('podvault.data.collection.requests.get', get)


def test_results_keep_only_addable_feeds_and_safe_artwork(monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    with apple() as get:
        result = services.find_podcasts('planet money')
    assert get.call_args.kwargs['params']['term'] == 'planet money' and get.call_args.kwargs['params']['media'] == 'podcast'
    assert [(h.title, h.author, h.feed_url) for h in result.hits] == [
        ('Planet Money', 'NPR', 'https://feeds.npr.org/510289/podcast.xml'), ('Plain Art', 'Z', 'https://ex.com/f.xml')]
    assert result.hits[0].artwork_url.startswith('https://') and result.hits[1].artwork_url is None


def test_apple_unreachable_gives_a_clear_message():
    with apple(fail=requests.ConnectionError('down')):
        result = services.find_podcasts('planet money')
    assert result.hits == [] and 'paste the feed URL' in result.error


def test_too_short_terms_do_not_call_apple():
    with apple() as get:
        assert services.find_podcasts(' p ').hits == []
    get.assert_not_called()


def test_home_page_shows_results_with_add_buttons(isolated_env, monkeypatch):
    from conftest import csrf_data
    from podvault.web.app import app
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    client = TestClient(app)
    token = csrf_data(client)['csrf_token']
    with apple():
        html = client.get('/', params={'find': 'planet money'}).text
    assert 'Planet Money' in html and 'NPR' in html and 'Sneaky' not in html
    assert 'name="feed_url" value="https://feeds.npr.org/510289/podcast.xml"' in html
    assert f'name="csrf_token" value="{token}"' in html  # each Add button is a protected POST
    assert 'your search is sent to Apple' in html
    assert 'javascript:alert' not in html


def test_home_page_without_a_search_does_not_call_apple(isolated_env):
    from podvault.web.app import app
    with apple() as get:
        TestClient(app).get('/')
    get.assert_not_called()


def test_adding_a_found_podcast_uses_the_normal_add_flow(isolated_env, feed_df_factory):
    from conftest import csrf_data
    from podvault.web.app import app
    client = TestClient(app, follow_redirects=False)
    with patch('podvault.web.routes.get_job_runner') as runner:
        runner.return_value.submit.return_value = 'job-1'
        resp = client.post('/podcasts', data=csrf_data(client, {'feed_url': 'https://feeds.npr.org/510289/podcast.xml'}),
                           headers={'User-Agent': 'Mozilla/5.0'})
    assert resp.status_code == 303
    assert runner.return_value.submit.call_args.args[:3] == ('add_feed', services.add_feed, 'https://feeds.npr.org/510289/podcast.xml')
