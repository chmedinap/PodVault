"""Every outbound request identifies itself as PodVault, or as PODVAULT_USER_AGENT (issue #6)."""

import uuid

import pytest
import requests

import podvault
from podvault import config
from podvault.data import collection
from podvault.download import downloader
from podvault.services import notify


@pytest.fixture
def sent(monkeypatch):
    """User-Agent of every request that reaches the network layer; each gets an empty 200."""
    agents = []

    def fake_send(self, prepared, **kwargs):
        agents.append(prepared.headers.get('User-Agent'))
        response = requests.Response()
        response.status_code = 200
        response._content = b'{"results": []}'
        response.url = prepared.url
        response.request = prepared
        return response

    monkeypatch.setattr(requests.sessions.Session, 'send', fake_send)
    monkeypatch.setattr(config, 'NTFY_URL', 'https://ntfy.example.com/topic')
    monkeypatch.setattr(config, 'WEBHOOK_URL', 'https://hooks.example.com/podvault')
    return agents


def _call_every_outbound_request():
    collection.fetch_rss(f'https://feeds.example.com/{uuid.uuid4().hex}.xml')  # a new URL: fetch_rss caches
    downloader._get_external('https://cdn.example.com/episode.mp3', timeout=5)
    collection.search_apple_podcasts('anything')
    for lookup in (collection.get_rss_from_apple_podcast, collection.get_apple_podcast_info):
        try:
            lookup('https://podcasts.apple.com/us/podcast/some-show/id123456789')
        except Exception:
            pass  # the empty lookup result is an error; only the request matters here
    notify.notify('test', 'Title', 'Message')


def test_default_user_agent_names_podvault_and_its_version(sent):
    _call_every_outbound_request()
    assert len(sent) == 7
    assert set(sent) == {f'PodVault/{podvault.__version__} (+https://podvault.dev)'}


def test_custom_user_agent_is_sent_everywhere(sent, monkeypatch):
    monkeypatch.setattr(config, 'USER_AGENT', 'MyPodcatcher/2.0')
    _call_every_outbound_request()
    assert len(sent) == 7
    assert set(sent) == {'MyPodcatcher/2.0'}
