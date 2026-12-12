"""Transcripts and chapters (Podcasting 2.0) are archived next to the audio, and moved by migrate-layout."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from podvault import config, services
from podvault.data import collection
from podvault.data.collection import get_episode_xml_from_rss
from podvault.database.connection import get_db_connection
from podvault.download.extras import episode_extras

URL = 'https://feeds.example.com/talk.xml'
NS = 'xmlns:podcast="https://podcastindex.org/namespace/1.0"'


def item(extras=''):
    return (f'<item><title>Ep One</title><guid>e1</guid><pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate>'
            f'<enclosure url="https://cdn.example.com/e1.mp3" type="audio/mpeg"/>{extras}</item>')


def rss(extras='', head=''):
    return (f'<?xml version="1.0"?>{head}<rss version="2.0" {NS}><channel><title>Talk Show</title>'
            f'{item(extras)}</channel></rss>').encode()


@pytest.fixture(autouse=True)
def real_episode_xml(monkeypatch):
    # conftest stubs this out to keep the suite offline; here requests.get is mocked, so use the real one
    monkeypatch.setattr('podvault.download.downloader.get_episode_xml_from_rss', get_episode_xml_from_rss)


@pytest.fixture(autouse=True)
def empty_rss_cache():
    collection._rss_cache.clear(); collection._rss_cache_current_size = 0
    yield
    collection._rss_cache.clear(); collection._rss_cache_current_size = 0


def fake_fetch(url, file_path, *args, **kwargs):
    if 'broken' in url:
        raise OSError('connection reset')
    Path(file_path).parent.mkdir(parents=True, exist_ok=True)
    Path(file_path).write_bytes(f'content of {url}'.encode())


def _add_and_download(feed_xml):
    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=feed_xml)):
        result = services.add_feed(URL)
        assert result.success
        with patch('podvault.download.downloader._download_with_retry', side_effect=fake_fetch) as fetch:
            assert services.download_episode(result.feeds[0].podcast_name, 'e1').success
    with get_db_connection() as conn:
        saved = Path(conn.execute(f'SELECT Saved_Path FROM "{result.feeds[0].podcast_name}" WHERE id = ?', ('e1',)).fetchone()[0])
    return saved, fetch, result.feeds[0].podcast_name


# --- Reading the tags ---

def test_every_transcript_variant_and_the_chapters_are_found():
    extras = episode_extras(f'<item {NS}>'
        '<podcast:transcript url="https://ex.com/a.vtt" type="text/vtt"/>'
        '<podcast:transcript url="https://ex.com/a.srt" type="application/x-subrip" language="es"/>'
        '<podcast:transcript url="https://ex.com/a.vtt" type="text/vtt"/>'          # duplicate: kept once
        '<podcast:transcript url="https://ex.com/a.weird" type="application/unknown"/>'
        '<podcast:chapters url="https://ex.com/a.chapters.json" type="application/json+chapters"/></item>')
    assert extras == [('https://ex.com/a.vtt', '.transcript.vtt'), ('https://ex.com/a.srt', '.transcript.es.srt'),
                      ('https://ex.com/a.weird', '.transcript.weird'), ('https://ex.com/a.chapters.json', '.chapters.json')]


def test_feed_values_cannot_shape_the_file_path():
    extras = episode_extras(f'<item {NS}><podcast:transcript url="https://ex.com/x/../../etc.passwd" '
                            'type="nope" language="../../evil"/></item>')
    assert extras == [('https://ex.com/x/../../etc.passwd', '.transcript.txt')]  # bad language dropped, extension sanitized


def test_no_tags_or_broken_xml_means_no_extras():
    assert episode_extras('<item><title>x</title></item>') == []
    assert episode_extras('<item><unclosed>') == []


# --- Downloading ---

def test_download_saves_transcripts_and_chapters_next_to_the_audio(isolated_env):
    saved, _, _ = _add_and_download(rss(
        '<podcast:transcript url="https://ex.com/e1.vtt" type="text/vtt"/>'
        '<podcast:transcript url="https://ex.com/e1.srt" type="application/x-subrip" language="es"/>'
        '<podcast:chapters url="https://ex.com/e1.json" type="application/json+chapters"/>'))
    base = saved.with_suffix('')
    assert Path(f'{base}.transcript.vtt').read_bytes() == b'content of https://ex.com/e1.vtt'
    assert Path(f'{base}.transcript.es.srt').exists()
    assert Path(f'{base}.chapters.json').exists()


def test_download_latest_archives_the_same_files_as_any_other_download(isolated_env):
    feed = rss('<podcast:transcript url="https://ex.com/a.vtt" type="text/vtt"/>')
    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=feed)), \
         patch('podvault.download.downloader._download_with_retry', side_effect=fake_fetch):
        name = services.add_feed(URL).feeds[0].podcast_name
        assert services.download_last(name).success
    saved = Path(services.get_episode(name, 'e1').saved_path)
    assert '<guid>e1</guid>' in saved.with_suffix('.xml').read_text()
    assert saved.with_suffix('.transcript.vtt').exists()


def test_a_failing_transcript_does_not_fail_the_episode(isolated_env):
    saved, _, _ = _add_and_download(rss('<podcast:transcript url="https://broken.example.com/e1.vtt" type="text/vtt"/>'))
    assert saved.exists()
    assert not Path(f"{saved.with_suffix('')}.transcript.vtt").exists()


def test_private_transcript_urls_are_not_fetched(isolated_env, monkeypatch):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    _, fetch, _ = _add_and_download(rss('<podcast:transcript url="http://192.168.1.1/admin" type="text/plain"/>'))
    assert all('192.168' not in str(c.args[0]) for c in fetch.call_args_list)


def test_episode_without_extras_downloads_as_before(isolated_env):
    saved, fetch, _ = _add_and_download(rss())
    assert saved.exists() and fetch.call_count == 1  # just the audio


def test_xml_entity_declarations_are_not_parsed(isolated_env):
    bomb = rss(head='<!DOCTYPE rss [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>')
    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=bomb)):
        assert get_episode_xml_from_rss(URL, 'e1') is None


def test_episode_xml_matches_exactly_never_a_prefix(isolated_env):
    # Issue #1: newest first, so a substring match gave episode 65 the XML of 659, and a blank id
    # or a <link> every item shares (private feeds) gave every episode the first item's XML
    feed = (f'<rss version="2.0"><channel>'
            f'<item><title>659: Lose</title><guid>https://atp.fm/659</guid><link>https://p.com/</link></item>'
            f'<item><title>65: Casey</title><guid>https://atp.fm/65</guid><link>https://p.com/</link></item>'
            f'<item><title>No guid</title><link>https://p.com/</link><enclosure url="https://cdn.com/x.mp3"/></item>'
            f'</channel></rss>').encode()
    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=feed)):
        assert '65: Casey' in get_episode_xml_from_rss(URL, 'https://atp.fm/65', '65: Casey', 'https://p.com/')
        assert 'No guid' in get_episode_xml_from_rss(URL, 'https://cdn.com/x.mp3', None, 'https://p.com/')
        assert get_episode_xml_from_rss(URL, '', None, 'https://p.com/') is None
        assert get_episode_xml_from_rss(URL, 'https://atp.fm/6', '5: Other') is None


def test_check_xml_finds_and_rewrites_a_sidecar_saved_for_another_episode(isolated_env):
    saved, _, name = _add_and_download(rss())
    sidecar = saved.with_suffix('.xml')
    assert services.check_sidecars(name).issues == []  # the right one is left alone

    sidecar.write_text('<rss><channel><item><title>Ep 100</title><guid>e100</guid></item></channel></rss>')
    dry = services.check_sidecars(name)
    assert [i.status for i in dry.issues] == ['wrong'] and 'e100' in sidecar.read_text()  # dry run writes nothing

    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=rss())):
        fixed = services.check_sidecars(name, apply=True)
    assert [i.status for i in fixed.issues] == ['fixed']
    assert '<guid>e1</guid>' in sidecar.read_text() and services.check_sidecars(name).issues == []


# --- Migration ---

def test_migrate_layout_moves_transcripts_and_chapters_too(isolated_env):
    saved, _, name = _add_and_download(rss(
        '<podcast:transcript url="https://ex.com/e1.vtt" type="text/vtt"/>'
        '<podcast:chapters url="https://ex.com/e1.json" type="application/json+chapters"/>'))
    services.update_settings('{podcast_name}/moved/{year}', '{episode_title} - {podcast_name}')
    result = services.migrate_layout(apply=True)
    assert all(m.status in ('moved', 'skipped') for m in result.moves), result.moves
    with get_db_connection() as conn:
        new_audio = Path(conn.execute(f'SELECT Saved_Path FROM "{name}" WHERE id = ?', ('e1',)).fetchone()[0])
    assert 'moved' in new_audio.parts and new_audio.exists()
    for suffix in ('.transcript.vtt', '.chapters.json'):
        assert Path(f"{new_audio.with_suffix('')}{suffix}").exists(), suffix
        assert not Path(f"{saved.with_suffix('')}{suffix}").exists(), suffix


def test_one_failing_extra_does_not_stop_the_others(isolated_env):
    saved, _, _ = _add_and_download(rss(
        '<podcast:transcript url="https://broken.example.com/e1.vtt" type="text/vtt"/>'
        '<podcast:chapters url="https://ex.com/e1.json" type="application/json+chapters"/>'))
    assert Path(f"{saved.with_suffix('')}.chapters.json").exists()


# --- Serving them (T10) ---

from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

ALL_EXTRAS = ('<podcast:transcript url="https://ex.com/e1.vtt" type="text/vtt"/>'
              '<podcast:transcript url="https://ex.com/e1.html" type="text/html" language="es"/>'
              '<podcast:chapters url="https://ex.com/e1.json" type="application/json+chapters"/>')


def _client():
    from podvault.web.app import app
    return TestClient(app)


def test_own_feed_lists_archived_transcripts_and_chapters(isolated_env):
    _, _, name = _add_and_download(rss(ALL_EXTRAS))
    import xml.etree.ElementTree as ET
    feed = ET.fromstring(_client().get(f'/podcasts/{name}/feed.xml').content)
    ns = '{https://podcastindex.org/namespace/1.0}'
    transcripts = [t.attrib for t in feed.iter(ns + 'transcript')]
    chapters = [c.attrib for c in feed.iter(ns + 'chapters')]
    assert {t['type'] for t in transcripts} == {'text/vtt', 'text/html'}
    assert [t.get('language') for t in transcripts if t['type'] == 'text/html'] == ['es']
    assert chapters[0]['type'] == 'application/json+chapters'
    for attrs in transcripts + chapters:  # every URL points back at our copy, not the publisher
        query = parse_qs(urlsplit(attrs['url']).query)
        assert urlsplit(attrs['url']).path == f'/podcasts/{name}/feed/extra' and query['id'] == ['e1']


def test_feed_has_no_extra_tags_when_nothing_was_archived(isolated_env):
    _, _, name = _add_and_download(rss())
    assert b'podcastindex' not in _client().get(f'/podcasts/{name}/feed.xml').content


def test_extra_route_serves_files_sandboxed_with_their_type(isolated_env):
    _, _, name = _add_and_download(rss(ALL_EXTRAS))
    client = _client()
    vtt = client.get(f'/podcasts/{name}/feed/extra', params={'id': 'e1', 'file': '.transcript.vtt'})
    assert vtt.status_code == 200 and vtt.headers['content-type'].startswith('text/vtt')
    assert vtt.content == b'content of https://ex.com/e1.vtt'
    html = client.get(f'/podcasts/{name}/feed/extra', params={'id': 'e1', 'file': '.transcript.es.html'})
    assert html.headers['content-type'].startswith('text/html')
    assert html.headers['content-security-policy'] == 'sandbox'  # feed HTML can't run scripts on our origin
    chapters = client.get(f'/podcasts/{name}/feed/extra', params={'id': 'e1', 'file': '.chapters.json'})
    assert chapters.status_code == 200 and chapters.headers['content-type'].startswith('application/json+chapters')


@pytest.mark.parametrize('file', ['.mp3', '.xml', '.jpg', '/../../etc/passwd', '.transcript.vtt/../../x',
                                  '.transcript.de.vtt', '', '.chapters.json.bak'])
def test_extra_route_only_serves_saved_transcripts_and_chapters(isolated_env, file):
    _, _, name = _add_and_download(rss(ALL_EXTRAS))
    assert _client().get(f'/podcasts/{name}/feed/extra', params={'id': 'e1', 'file': file}).status_code == 404


def test_feed_token_opens_extras_read_only(isolated_env, monkeypatch):
    from podvault.web import auth
    _, _, name = _add_and_download(rss(ALL_EXTRAS))
    monkeypatch.setattr(config, 'WEB_USERNAME', 'admin')
    monkeypatch.setattr(config, 'WEB_PASSWORD', 'pw')
    client = _client()
    params = {'id': 'e1', 'file': '.transcript.vtt', 'token': auth.feed_token()}
    assert client.get(f'/podcasts/{name}/feed/extra', params=params).status_code == 200
    assert client.get(f'/podcasts/{name}/feed/extra', params={**params, 'token': 'wrong'}, follow_redirects=False).status_code in (302, 303, 401)
    assert client.get(f'/podcasts/{name}', params={'token': auth.feed_token()}, follow_redirects=False).status_code in (302, 303, 401)


def test_episode_page_links_to_the_archived_files(isolated_env):
    _, _, name = _add_and_download(rss(ALL_EXTRAS))
    html = _client().get(f'/podcasts/{name}/episodes/e1').text
    assert 'Transcripts &amp; chapters' in html
    assert 'file=.transcript.vtt' in html and 'file=.chapters.json' in html and '· es' in html
