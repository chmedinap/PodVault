"""
Tests for `services.feeds` — in particular a regression test for the
data-loss bug fixed early on: re-processing a feed used to
`to_sql(if_exists='replace')` the whole table, silently wiping every
episode's download status, saved path, and custom title.
"""

from pathlib import Path
from unittest.mock import patch

from podvault import config, services
from podvault.database.connection import get_db_connection
from podvault.database.queries import validate_and_quote_table_name
from podvault.database.schema import add_download_columns_to_table
from podvault.services.feeds import read_feeds_file


def _mark_downloaded(podcast_name, episode_id, saved_path, custom_title=None):
    with get_db_connection(config.DB_PATH) as conn:
        add_download_columns_to_table(conn, podcast_name)
        safe_table = validate_and_quote_table_name(podcast_name)
        conn.execute(
            f"UPDATE {safe_table} SET status='downloaded', Saved_Path=?, custom_title=? WHERE id=?",
            (saved_path, custom_title, episode_id),
        )
        conn.commit()


def test_add_feed_creates_podcast(isolated_env, feed_df_factory):
    df = feed_df_factory()
    with patch('podvault.services.feeds.collect_data', return_value=df):
        result = services.add_feed('https://example.com/test_podcast.xml')

    assert result.success
    assert len(result.feeds) == 1
    assert result.feeds[0].podcast_name == 'test_podcast'
    assert result.feeds[0].episodes_found == 2


def test_add_feed_rejects_invalid_url(isolated_env):
    result = services.add_feed('not-a-url')
    assert not result.success
    assert result.error


def test_resyncing_feed_preserves_download_state(isolated_env, feed_df_factory):
    df = feed_df_factory()
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    _mark_downloaded('test_podcast', 'ep-1', '/fake/path/ep1.mp3', custom_title='My Custom Name')

    # Re-sync the exact same feed content
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        result = services.add_feed('https://example.com/test_podcast.xml')

    assert result.success
    episodes = services.list_episodes('test_podcast').episodes
    ep1 = next(e for e in episodes if e.episode_id == 'ep-1')
    assert ep1.status == 'downloaded'
    assert ep1.saved_path == '/fake/path/ep1.mp3'
    assert ep1.custom_title == 'My Custom Name'


def test_resyncing_feed_preserves_missing_status(isolated_env, feed_df_factory):
    df = feed_df_factory()
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    with get_db_connection(config.DB_PATH) as conn:
        add_download_columns_to_table(conn, 'test_podcast')
        conn.execute("UPDATE test_podcast SET status='missing' WHERE id='ep-1'")
        conn.commit()

    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    episodes = services.list_episodes('test_podcast').episodes
    ep1 = next(e for e in episodes if e.episode_id == 'ep-1')
    assert ep1.status == 'missing'


def test_resyncing_feed_adds_new_episodes_without_disturbing_existing(isolated_env, feed_df_factory):
    df = feed_df_factory()
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    _mark_downloaded('test_podcast', 'ep-1', '/fake/ep1.mp3')

    df_with_new_episode = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-08'},
        {'id': 'ep-3', 'title': 'Episode Three (new)', 'published': '2024-01-15'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df_with_new_episode):
        result = services.add_feed('https://example.com/test_podcast.xml')

    assert result.feeds[0].episodes_found == 3
    episodes = services.list_episodes('test_podcast').episodes
    assert len(episodes) == 3

    ep1 = next(e for e in episodes if e.episode_id == 'ep-1')
    assert ep1.status == 'downloaded'
    assert ep1.saved_path == '/fake/ep1.mp3'

    ep3 = next(e for e in episodes if e.episode_id == 'ep-3')
    assert ep3.status == 'not downloaded'


def test_episode_removed_from_feed_is_kept_and_flagged(isolated_env, feed_df_factory):
    """A podcast delisting an old episode (or a feed shrinking to its last N items)
    must not delete PodVault's record of it (PodVault is a vault: it keeps what the feed drops)."""
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-08'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    _mark_downloaded('test_podcast', 'ep-1', '/fake/ep1.mp3')

    shrunk_df = feed_df_factory(episodes=[
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-08'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=shrunk_df):
        result = services.add_feed('https://example.com/test_podcast.xml')

    assert result.success
    # episodes_found reflects what the feed itself contained, not the merged total
    assert result.feeds[0].episodes_found == 1

    episodes = services.list_episodes('test_podcast').episodes
    assert len(episodes) == 2  # ep-1 is still on record, just no longer live

    ep1 = next(e for e in episodes if e.episode_id == 'ep-1')
    assert ep1.in_feed is False
    assert ep1.status == 'downloaded'  # download state untouched
    assert ep1.saved_path == '/fake/ep1.mp3'

    ep2 = next(e for e in episodes if e.episode_id == 'ep-2')
    assert ep2.in_feed is True


def test_episode_reappearing_in_feed_is_marked_in_feed_again(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-08'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    shrunk_df = feed_df_factory(episodes=[{'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-08'}])
    with patch('podvault.services.feeds.collect_data', return_value=shrunk_df):
        services.add_feed('https://example.com/test_podcast.xml')

    ep1 = next(e for e in services.list_episodes('test_podcast').episodes if e.episode_id == 'ep-1')
    assert ep1.in_feed is False

    # ep-1 is back in a later fetch (e.g. the podcast un-deleted it)
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    ep1_again = next(e for e in services.list_episodes('test_podcast').episodes if e.episode_id == 'ep-1')
    assert ep1_again.in_feed is True


def test_resyncing_feed_preserves_checksum_for_still_present_episode(isolated_env, feed_df_factory):
    df = feed_df_factory()
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    with get_db_connection(config.DB_PATH) as conn:
        add_download_columns_to_table(conn, 'test_podcast')
        conn.execute(
            "UPDATE test_podcast SET status='downloaded', Saved_Path=?, Checksum=?, checksum_status='ok' WHERE id='ep-1'",
            ('/fake/ep1.mp3', 'deadbeef' * 8),
        )
        conn.commit()

    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    with get_db_connection(config.DB_PATH) as conn:
        row = conn.execute("SELECT Checksum, checksum_status FROM test_podcast WHERE id='ep-1'").fetchone()
    assert row[0] == 'deadbeef' * 8
    assert row[1] == 'ok'


def _sync(df, url):
    with patch('podvault.services.feeds.collect_data', return_value=df), get_db_connection(config.DB_PATH) as conn:
        return services.process_single_feed(conn, url)


def test_feed_that_changes_its_title_keeps_its_table(isolated_env, feed_df_factory):
    url = 'https://example.com/show.xml'
    first = feed_df_factory(podcast_name='my_show')
    first.attrs['rss_feed_url'] = url
    assert _sync(first, url).podcast_name == 'my_show'
    _mark_downloaded('my_show', 'ep-1', '/downloads/ep1.mp3')

    renamed = feed_df_factory(podcast_name='my_show_rebrand')
    renamed.attrs['rss_feed_url'] = url
    result = _sync(renamed, url)

    assert result.podcast_name == 'my_show'  # same feed URL -> same podcast, history intact
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute("SELECT status FROM my_show WHERE id = 'ep-1'").fetchone()[0] == 'downloaded'
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'my_show_rebrand'").fetchone()


def test_different_feed_with_same_title_gets_its_own_table(isolated_env, feed_df_factory):
    a = feed_df_factory(podcast_name='daily_news')
    a.attrs['rss_feed_url'] = 'https://a.example.com/feed.xml'
    b = feed_df_factory(podcast_name='daily_news')
    b.attrs['rss_feed_url'] = 'https://b.example.com/feed.xml'

    assert _sync(a, 'https://a.example.com/feed.xml').podcast_name == 'daily_news'
    assert _sync(b, 'https://b.example.com/feed.xml').podcast_name == 'daily_news_2'


def test_podcast_named_like_an_internal_table_does_not_overwrite_it(isolated_env, feed_df_factory):
    with get_db_connection(config.DB_PATH) as conn:
        from podvault.database import jobs as jobs_db
        jobs_db.create_job(conn, 'job-1', 'add_feed')

    df = feed_df_factory(podcast_name='jobs')
    result = _sync(df, 'https://example.com/jobs.xml')

    assert result.podcast_name == 'jobs_podcast'
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute("SELECT job_type FROM jobs WHERE id = 'job-1'").fetchone()[0] == 'add_feed'


def test_add_feed_result_reflects_only_the_new_feed(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        assert services.add_feed('https://example.com/test_podcast.xml').success

    # A broken feed is not "successful" just because another feed in feeds.txt still syncs
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory().iloc[0:0]) as fetch:
        result = services.add_feed('https://example.com/broken.xml')

    assert not result.success
    assert [f.feed_url for f in result.feeds] == ['https://example.com/broken.xml']
    assert fetch.call_count == 1  # the rest of feeds.txt is not re-synced


def test_feed_split_before_url_matching_keeps_syncing_into_the_original(isolated_env, feed_df_factory):
    # Before 1.3.2 a renamed feed became a second podcast with the same feed URL in `summary`
    url = 'https://example.com/show.xml'
    for name in ('my_show', 'my_show_rebrand'):
        df = feed_df_factory(podcast_name=name)
        df.attrs['rss_feed_url'] = url
        with patch('podvault.services.feeds._table_name_for_feed', return_value=name):
            _sync(df, url)

    renamed_again = feed_df_factory(podcast_name='my_show_new_name')
    renamed_again.attrs['rss_feed_url'] = url
    assert _sync(renamed_again, url).podcast_name == 'my_show'


def test_repoint_feed_keeps_the_podcast_when_its_feed_moves(isolated_env, feed_df_factory):
    old_url, new_url = 'https://old.example.com/show.xml', 'https://new.example.com/show.xml'
    first = feed_df_factory(podcast_name='my_show')
    first.attrs['rss_feed_url'] = old_url
    with patch('podvault.services.feeds.collect_data', return_value=first):
        assert services.add_feed(old_url).success
    _mark_downloaded('my_show', 'ep-1', '/downloads/ep1.mp3')
    Path(config.FEEDS_FILE).write_text(f"# my feeds\n{old_url}\nhttps://other.example.com/x.xml\n", encoding='utf-8')

    moved = feed_df_factory(podcast_name='my_show')
    moved.attrs['rss_feed_url'] = new_url
    with patch('podvault.services.feeds.collect_data', return_value=moved):
        result = services.repoint_feed('my_show', new_url)

    assert result.success
    assert result.feeds[0].podcast_name == 'my_show'  # not my_show_2
    assert read_feeds_file() == ['https://other.example.com/x.xml', new_url]
    assert Path(config.FEEDS_FILE).read_text(encoding='utf-8').startswith('# my feeds\n')
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute("SELECT rss_feed_url FROM summary WHERE name = 'my_show'").fetchone()[0] == new_url
        assert conn.execute("SELECT status FROM my_show WHERE id = 'ep-1'").fetchone()[0] == 'downloaded'
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'my_show_2'").fetchone()


def test_repoint_feed_refuses_a_url_owned_by_another_podcast(isolated_env, feed_df_factory):
    for name in ('show_a', 'show_b'):
        df = feed_df_factory(podcast_name=name)
        with patch('podvault.services.feeds.collect_data', return_value=df):
            assert services.add_feed(f'https://example.com/{name}.xml').success

    result = services.repoint_feed('show_a', 'https://example.com/show_b.xml')

    assert not result.success
    assert 'show_b' in result.error


def test_repoint_feed_replaces_an_apple_link_that_resolves_to_the_old_feed(isolated_env, feed_df_factory):
    old_url, new_url = 'https://old.example.com/show.xml', 'https://new.example.com/show.xml'
    apple_url = 'https://podcasts.apple.com/us/podcast/my-show/id123'
    df = feed_df_factory(podcast_name='my_show')
    df.attrs['rss_feed_url'] = old_url
    with patch('podvault.services.feeds.collect_data', return_value=df):
        assert services.add_feed(old_url).success
    Path(config.FEEDS_FILE).write_text(f"{apple_url}\n", encoding='utf-8')
    df.attrs['rss_feed_url'] = new_url

    resolve = {apple_url: old_url}
    with patch('podvault.services.feeds.collect_data', return_value=df), \
            patch('podvault.services.feeds.normalize_feed_url', side_effect=lambda u: resolve.get(u, u)):
        assert services.repoint_feed('my_show', new_url).success

    # Left in place, the Apple line would sync the old feed again as "my_show_2"
    assert read_feeds_file() == [new_url]


def test_repoint_feed_to_a_dead_feed_changes_nothing(isolated_env, feed_df_factory):
    old_url = 'https://old.example.com/show.xml'
    df = feed_df_factory(podcast_name='my_show')
    df.attrs['rss_feed_url'] = old_url
    with patch('podvault.services.feeds.collect_data', return_value=df):
        assert services.add_feed(old_url).success

    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory().iloc[0:0]):
        result = services.repoint_feed('my_show', 'https://typo.example.com/shw.xml')

    assert not result.success
    assert 'nothing was changed' in result.error
    assert read_feeds_file() == [old_url]
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute("SELECT rss_feed_url FROM summary WHERE name = 'my_show'").fetchone()[0] == old_url


# --- New-episode counting (1.5.0 T6) ---

def test_new_episodes_counts_only_what_the_podcast_did_not_have(isolated_env, feed_df_factory):
    url = 'https://example.com/test_podcast.xml'
    two = [{'id': 'ep-1', 'title': 'One', 'published': '2024-01-01'}, {'id': 'ep-2', 'title': 'Two', 'published': '2024-01-08'}]
    three = two + [{'id': 'ep-3', 'title': 'Three', 'published': '2024-01-15'}]

    assert _sync(feed_df_factory(episodes=two), url).new_episodes == 2      # first sync: everything is new
    assert _sync(feed_df_factory(episodes=two), url).new_episodes == 0      # nothing changed
    result = _sync(feed_df_factory(episodes=three), url)
    assert (result.new_episodes, result.episodes_found) == (1, 3)           # one episode added to the feed
    assert _sync(feed_df_factory(episodes=two[:1]), url).new_episodes == 0  # episodes leaving the feed aren't "new"


def test_scheduled_sync_message_says_how_many_are_new(isolated_env, feed_df_factory):
    two = [{'id': 'ep-1', 'title': 'One', 'published': '2024-01-01'}, {'id': 'ep-2', 'title': 'Two', 'published': '2024-01-08'}]
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=two)):
        services.add_feed('https://example.com/test_podcast.xml')
    services.set_podcast_schedule('test_podcast', interval_hours=6, auto_download=False)

    with patch('podvault.services.feeds.collect_data',
               return_value=feed_df_factory(episodes=two + [{'id': 'ep-3', 'title': 'Three', 'published': '2024-01-15'}])):
        outcome = services.run_due_checks().checked[0]

    assert outcome.new_episodes == 1
    with get_db_connection(config.DB_PATH) as conn:
        message = conn.execute("SELECT message FROM jobs WHERE job_type = 'scheduled_sync' ORDER BY created_at DESC").fetchone()[0]
    assert message == '1 new episode(s), 3 in the feed'


def test_add_feed_refuses_the_same_show_under_a_second_url(isolated_env, feed_df_factory):
    first = feed_df_factory(podcast_name='my_show')
    first.attrs['rss_feed_url'] = 'https://a.example.com/show.xml'
    with patch('podvault.services.feeds.collect_data', return_value=first):
        assert services.add_feed('https://a.example.com/show.xml').success

    again = feed_df_factory(podcast_name='my_show')
    again.attrs['rss_feed_url'] = 'https://b.example.com/show.xml'
    with patch('podvault.services.feeds.collect_data', return_value=again):
        result = services.add_feed('https://b.example.com/show.xml', refuse_same_title=True)

    assert not result.success
    assert 'already in your library (my_show)' in result.error
    assert read_feeds_file() == ['https://a.example.com/show.xml']  # nothing written
    with get_db_connection(config.DB_PATH) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'my_show_2'").fetchone()

    # The CLI default still adds it as a separate podcast
    with patch('podvault.services.feeds.collect_data', return_value=again):
        assert services.add_feed('https://b.example.com/show.xml').feeds[0].podcast_name == 'my_show_2'


def test_add_feed_with_duplicate_check_still_resyncs_the_same_url(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        assert services.add_feed('https://example.com/test_podcast.xml').success
        assert services.add_feed('https://example.com/test_podcast.xml', refuse_same_title=True).success


def _downloaded_podcast(feed_df_factory, mock_download, name='test_podcast'):
    df = feed_df_factory(podcast_name=name, episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        assert services.add_feed(f'https://example.com/{name}.xml').success
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all(name, require_confirmation=False)
    return Path(services.list_episodes(name).episodes[0].saved_path)


def test_remove_podcast_keeps_files_by_default(isolated_env, feed_df_factory, mock_download):
    audio = _downloaded_podcast(feed_df_factory, mock_download)

    result = services.remove_podcast('test_podcast')

    assert result.success and result.files_deleted == 0
    assert audio.exists()
    assert read_feeds_file() == []
    assert not services.list_podcasts().podcasts
    with get_db_connection(config.DB_PATH) as conn:
        assert not conn.execute("SELECT 1 FROM summary WHERE name = 'test_podcast'").fetchone()


def test_remove_podcast_can_delete_only_its_own_files(isolated_env, feed_df_factory, mock_download):
    audio = _downloaded_podcast(feed_df_factory, mock_download)
    sidecar = audio.with_name(audio.stem + '.transcript.vtt')
    sidecar.write_text('WEBVTT', encoding='utf-8')
    neighbour = audio.with_name('another episode.mp3')  # shares the folder, belongs to something else
    neighbour.write_bytes(b'keep me')

    result = services.remove_podcast('test_podcast', delete_files=True)

    assert result.success
    assert result.files_deleted == 2 and result.bytes_freed > 0
    assert not audio.exists() and not sidecar.exists()
    assert neighbour.exists()


def test_remove_podcast_cleans_up_empty_folders_but_not_the_downloads_root(isolated_env, feed_df_factory, mock_download):
    audio = _downloaded_podcast(feed_df_factory, mock_download)

    services.remove_podcast('test_podcast', delete_files=True)

    assert not audio.parent.exists()
    assert Path(config.DOWNLOADS_FOLDER).is_dir()


def test_remove_podcast_refuses_while_a_job_runs_for_it(isolated_env, feed_df_factory, mock_download):
    from podvault.database import jobs as jobs_db
    _downloaded_podcast(feed_df_factory, mock_download)
    with get_db_connection(config.DB_PATH) as conn:
        jobs_db.create_job(conn, 'job-x', 'download_all', podcast_name='test_podcast')

    result = services.remove_podcast('test_podcast', delete_files=True)

    assert not result.success
    assert 'queued or running' in result.error
    assert services.list_episodes('test_podcast').episodes  # untouched


def test_remove_podcast_rejects_internal_tables_and_unknown_names(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    assert not services.remove_podcast('summary').success
    assert not services.remove_podcast('nope').success
    with get_db_connection(config.DB_PATH) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'summary'").fetchone()
