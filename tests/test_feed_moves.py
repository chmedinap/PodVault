"""
A feed that announces a new address (<itunes:new-feed-url>) is followed
automatically: same podcast, history and downloads kept, one hop per sync,
and anything doubtful leaves the podcast where it was.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from podvault import config, services
from podvault.data import collection
from podvault.database.connection import get_db_connection
from podvault.services.feeds import read_feeds_file

OLD, NEW, THIRD = 'https://old.example.com/show.xml', 'https://new.example.com/show.xml', 'https://third.example.com/show.xml'


def rss(moved_to=None, title='Moving Show', guids=('e1', 'e2')):
    move = f'<itunes:new-feed-url>{moved_to}</itunes:new-feed-url>' if moved_to else ''
    items = ''.join(f'<item><title>{g}</title><guid>{g}</guid><pubDate>Mon, 01 Jan 2024 10:00:00 +0000</pubDate>'
                    f'<enclosure url="https://cdn.example.com/{g}.mp3" type="audio/mpeg"/></item>' for g in guids)
    return (f'<?xml version="1.0"?><rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
            f'<channel><title>{title}</title>{move}{items}</channel></rss>').encode()


def web(feeds):
    """requests.get stand-in serving `feeds` ({url: xml bytes}); other URLs don't resolve."""
    _clear_rss_cache()  # what the "web" serves changed; a copy cached earlier in the test would hide it
    def get(url, timeout=None, **kwargs):
        if url not in feeds:
            raise requests.ConnectionError(f'no route to {url}')
        return MagicMock(status_code=200, content=feeds[url])
    return patch('podvault.data.collection.requests.get', side_effect=get)


def _clear_rss_cache():
    collection._rss_cache.clear()
    collection._rss_cache_current_size = 0


@pytest.fixture(autouse=True)
def empty_rss_cache():
    _clear_rss_cache()
    yield
    _clear_rss_cache()


def _summary_url(name):
    with get_db_connection(config.DB_PATH) as conn:
        return conn.execute("SELECT rss_feed_url FROM summary WHERE name = ?", (name,)).fetchone()[0]


def _add_old_feed():
    with web({OLD: rss()}):
        result = services.add_feed(OLD)
    assert result.success
    name = result.feeds[0].podcast_name
    with get_db_connection(config.DB_PATH) as conn:
        conn.execute(f'UPDATE "{name}" SET status = ? WHERE id = ?', (config.EPISODE_STATUS_DOWNLOADED, 'e1'))
        conn.commit()
    Path(config.FEEDS_FILE).write_text(f"# my podcasts\n{OLD}\n", encoding='utf-8')
    return name


def _sync(feeds, url=OLD):
    with web(feeds), get_db_connection(config.DB_PATH) as conn:
        return services.process_single_feed(conn, url)


def test_moved_feed_is_followed_and_keeps_the_podcast(isolated_env):
    name = _add_old_feed()
    result = _sync({OLD: rss(moved_to=NEW), NEW: rss(guids=('e1', 'e2', 'e3'))})

    assert result.success and result.podcast_name == name and result.moved_from == OLD
    assert result.episodes_found == 3  # synced from the new address
    assert _summary_url(name) == NEW
    assert read_feeds_file() == [NEW]
    assert Path(config.FEEDS_FILE).read_text(encoding='utf-8').startswith('# my podcasts\n')
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute(f'SELECT status FROM "{name}" WHERE id = ?', ('e1',)).fetchone()[0] == config.EPISODE_STATUS_DOWNLOADED
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    assert f'{name}_2' not in tables
    assert f'{name} moved to {NEW}' in str(services.results.ProcessFeedsResult(feeds=[result]))


def test_only_one_hop_per_sync(isolated_env):
    name = _add_old_feed()
    _sync({OLD: rss(moved_to=NEW), NEW: rss(moved_to=THIRD), THIRD: rss()})
    assert _summary_url(name) == NEW  # THIRD waits for the next sync


def test_feeds_pointing_at_each_other_stay_put(isolated_env):
    name = _add_old_feed()
    result = _sync({OLD: rss(moved_to=NEW), NEW: rss(moved_to=OLD)})
    assert result.success and result.moved_from is None
    assert _summary_url(name) == OLD


@pytest.mark.parametrize('feeds, why', [
    ({OLD: rss(moved_to='http://192.168.1.20/show.xml')}, 'private address'),
    ({OLD: rss(moved_to=NEW)}, 'new feed unreachable'),
    ({OLD: rss(moved_to=NEW), NEW: b'<html><body>gone</body></html>'}, 'new address is not a feed'),
    ({OLD: rss(moved_to='not a url')}, 'invalid URL'),
])
def test_doubtful_moves_are_not_followed(isolated_env, monkeypatch, feeds, why):
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)
    name = _add_old_feed()
    result = _sync(feeds)
    assert result.success, why  # the sync of the old address still counts
    assert result.moved_from is None and _summary_url(name) == OLD, why
    assert read_feeds_file() == [OLD], why


def test_move_to_a_feed_owned_by_another_podcast_is_not_followed(isolated_env):
    name = _add_old_feed()
    with web({NEW: rss(title='Other Show')}):
        assert services.add_feed(NEW).success
    _sync({OLD: rss(moved_to=NEW), NEW: rss(title='Other Show')})
    assert _summary_url(name) == OLD


def test_same_url_announced_is_not_a_move(isolated_env):
    name = _add_old_feed()
    result = _sync({OLD: rss(moved_to=OLD)})
    assert result.success and result.moved_from is None and _summary_url(name) == OLD


def test_scheduled_sync_follows_the_move_and_says_so(isolated_env):
    name = _add_old_feed()
    services.set_podcast_schedule(name, interval_hours=6, auto_download=False)
    with web({OLD: rss(moved_to=NEW), NEW: rss()}):
        result = services.run_due_checks()

    assert result.checked[0].success
    assert _summary_url(name) == NEW
    with get_db_connection(config.DB_PATH) as conn:
        message = conn.execute("SELECT message FROM jobs WHERE job_type = 'scheduled_sync' "
                               "ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    assert f'feed moved to {NEW}' in message


def test_new_episodes_add_up_across_the_move(isolated_env):
    _add_old_feed()  # has e1, e2
    result = _sync({OLD: rss(moved_to=NEW, guids=('e1', 'e2', 'e3')), NEW: rss(guids=('e1', 'e2', 'e3', 'e4'))})
    assert result.moved_from == OLD
    assert result.new_episodes == 2  # e3 from the old address, e4 from the new one


def test_following_a_move_notifies(isolated_env):
    _add_old_feed()
    with patch('podvault.services.feeds.notify') as sent:
        _sync({OLD: rss(moved_to=NEW), NEW: rss()})
    assert sent.call_args.args[0] == 'feed_moved' and NEW in sent.call_args.args[2]


def test_a_move_that_is_not_followed_does_not_notify(isolated_env):
    _add_old_feed()
    with patch('podvault.services.feeds.notify') as sent:
        _sync({OLD: rss(moved_to=NEW)})  # NEW unreachable
    assert not sent.called
