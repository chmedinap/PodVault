"""
A feed that can't be read says why, instead of "No episodes found", and is
fetched exactly once (no unvalidated feedparser.parse(url) fallback).
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from podvault import config, services
from podvault.data.collection import collect_data


def _response(body: bytes, status: int = 200):
    resp = MagicMock(status_code=status, content=body)
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(response=resp)
    return resp


@pytest.mark.parametrize('outcome, expected', [
    (requests.ConnectionError('NameResolutionError ...'), "Couldn't read the feed: couldn't connect to gone.example.com"),
    (requests.Timeout('read timed out'), "Couldn't read the feed: the server didn't answer within"),
    (_response(b'Not found', 404), "Couldn't read the feed: the server answered HTTP 404"),
    (_response(b'<!doctype html><html><body><h1>Oops</h1></body></html>'),
     "Couldn't read the feed: the address doesn't return an RSS feed"),
])
def test_unreadable_feed_says_why(isolated_env, outcome, expected):
    kwargs = {'side_effect': outcome} if isinstance(outcome, Exception) else {'return_value': outcome}
    with patch('podvault.data.collection.requests.get', **kwargs):
        result = services.add_feed('https://gone.example.com/feed.xml')

    assert not result.success
    assert result.feeds[0].error.startswith(expected)


def test_real_feed_without_episodes_still_says_no_episodes(isolated_env):
    empty = b'<?xml version="1.0"?><rss version="2.0"><channel><title>Empty Show</title></channel></rss>'
    with patch('podvault.data.collection.requests.get', return_value=_response(empty)):
        result = services.add_feed('https://empty.example.com/feed.xml')

    assert result.feeds[0].error == "No episodes found in feed"


def test_failed_download_is_not_retried_by_feedparser(isolated_env):
    # feedparser.parse(url) would fetch on its own, following redirects and skipping validate_feed_url
    with patch('podvault.data.collection.requests.get', side_effect=requests.ConnectionError('down')) as get, \
            patch('podvault.data.collection.feedparser.parse') as parse:
        df = collect_data('https://down.example.com/feed.xml')

    assert df.empty and df.attrs['fetch_error'] == "couldn't connect to down.example.com"
    assert get.call_count == 1
    parse.assert_not_called()


def test_private_feed_url_is_refused_without_any_request(isolated_env, monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    with patch('podvault.data.collection.requests.get') as get:
        df = collect_data('http://192.168.1.10/feed.xml')

    assert 'PODVAULT_ALLOW_PRIVATE_FEEDS' in df.attrs['fetch_error']
    get.assert_not_called()


def test_repoint_to_unreachable_feed_says_why_and_changes_nothing(isolated_env, feed_df_factory):
    df = feed_df_factory(podcast_name='my_show')
    df.attrs['rss_feed_url'] = 'https://old.example.com/show.xml'
    with patch('podvault.services.feeds.collect_data', return_value=df):
        assert services.add_feed('https://old.example.com/show.xml').success

    with patch('podvault.data.collection.requests.get', side_effect=requests.ConnectionError('down')):
        result = services.repoint_feed('my_show', 'https://typo.example.com/show.xml')

    assert result.error == "Couldn't read the feed: couldn't connect to typo.example.com; nothing was changed."
