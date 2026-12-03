"""Feeds without <guid> (LibriVox and others): each episode gets its own id, so one download marks one episode."""

import sqlite3
from unittest.mock import MagicMock, patch

from podvault import config, services
from podvault.database.connection import get_db_connection

GUIDLESS_FEED = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Poems</title>
<item><title>First Poem</title><enclosure url="https://cdn.example.com/first.mp3" length="0" type="audio/mpeg"/></item>
<item><title>Second Poem</title><enclosure url="https://cdn.example.com/second.mp3" length="0" type="audio/mpeg"/></item>
<item><title>Third Poem</title><enclosure url="https://cdn.example.com/third.mp3" length="0" type="audio/mpeg"/></item>
</channel></rss>"""
LEGACY = [  # what 1.7.0 stored for that feed: the same blank id three times
    {'id': '', 'title': t, 'published': '', 'link_direct': f'https://cdn.example.com/{n}.mp3'}
    for t, n in [('First Poem', 'first'), ('Second Poem', 'second'), ('Third Poem', 'third')]
]


def _add_guidless_feed():
    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=GUIDLESS_FEED)):
        return services.add_feed('https://example.com/poems.xml')


def _rows(table='poems'):
    with sqlite3.connect(config.DB_PATH) as conn:
        return conn.execute(f'SELECT id, title, status, Saved_Path FROM "{table}" ORDER BY title').fetchall()


def test_episodes_without_guid_get_their_audio_url_as_id(isolated_env, mock_download):
    result = _add_guidless_feed()
    assert result.success
    name = result.feeds[0].podcast_name
    ids = [e.episode_id for e in services.list_episodes(name).episodes]
    assert sorted(ids) == ['https://cdn.example.com/first.mp3', 'https://cdn.example.com/second.mp3',
                           'https://cdn.example.com/third.mp3']

    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_episode(name, 'https://cdn.example.com/second.mp3')
    statuses = {e.title: e.status for e in services.list_episodes(name).episodes}
    assert statuses == {'First Poem': 'not downloaded', 'Second Poem': 'downloaded', 'Third Poem': 'not downloaded'}


def test_sync_repairs_a_library_stored_with_blank_ids(isolated_env, feed_df_factory, mock_download):
    # Reproduce 1.7.0: one download marked all three episodes, with the same file
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory('poems', LEGACY)):
        services.add_feed('https://example.com/poems.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_episode('poems', '')
    assert len({r[3] for r in _rows()}) == 1 and all(r[2] == 'downloaded' for r in _rows())

    with patch('podvault.data.collection.requests.get', return_value=MagicMock(status_code=200, content=GUIDLESS_FEED)):
        with get_db_connection(config.DB_PATH) as conn:
            result = services.process_single_feed(conn, 'https://example.com/poems.xml')

    assert result.success and result.new_episodes == 0  # repaired episodes aren't "new" (no auto-download)
    rows = _rows()
    assert [r[0] for r in rows] == ['https://cdn.example.com/first.mp3', 'https://cdn.example.com/second.mp3',
                                    'https://cdn.example.com/third.mp3']
    assert all(r[2] == 'not downloaded' and r[3] is None for r in rows)  # unreliable state reset, no duplicates
