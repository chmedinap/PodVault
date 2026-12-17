"""
Smoke tests for the web interface via FastAPI's TestClient. These cover
the highest-value routes: adding a feed
and downloading go through the JobRunner (background thread), so a
regression that makes them block would hang these tests instead of the
whole app in production.
"""

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from conftest import csrf_data

from podvault import services
from podvault.database import jobs as jobs_db
from podvault.database.connection import get_db_connection
from podvault.jobs import get_job_runner
from podvault.web.app import app


def _job_id_from_redirect(location: str) -> str:
    """Job-submitting routes redirect with `?...&job_id=<id>` (Fase 22), not a `/jobs/{id}` path."""
    return parse_qs(urlparse(location).query)['job_id'][0]


def _poll_job(client, job_id, timeout=5):
    deadline = time.time() + timeout
    status = None
    while time.time() < deadline:
        status = client.get(f'/jobs/{job_id}/status').json()
        if status['status'] in ('success', 'failed'):
            return status
        time.sleep(0.05)
    raise TimeoutError(f"job {job_id} did not finish in time: {status}")


def test_dashboard_with_no_podcasts(isolated_env):
    client = TestClient(app)
    resp = client.get('/')
    assert resp.status_code == 200
    assert 'PodVault' in resp.text


def test_dashboard_lists_podcast(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/')
    assert resp.status_code == 200
    assert 'test_podcast' in resp.text


def test_podcast_detail_pagination(isolated_env, feed_df_factory):
    episodes = [
        {'id': f'ep-{i}', 'title': f'Episode {i}', 'published': f'2024-01-{(i % 28) + 1:02d}'}
        for i in range(1, 61)
    ]
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=episodes)):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast')
    assert resp.status_code == 200
    assert 'Page 1 of 2' in resp.text


def test_podcast_detail_unknown_podcast_redirects_to_dashboard(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.get('/podcasts/does_not_exist')
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/?msg=')


def test_add_podcast_runs_as_background_job(isolated_env, feed_df_factory):
    client = TestClient(app, follow_redirects=False)
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        resp = client.post('/podcasts', data={'feed_url': 'https://example.com/test_podcast.xml'})
        assert resp.status_code == 303
        assert 'job_id=' in resp.headers['location']
        job_id = _job_id_from_redirect(resp.headers['location'])
        # Poll inside the patch: the job runs in the background and must see the mocked feed
        status = _poll_job(client, job_id)

    assert status['status'] == 'success'
    assert status['message'] == '1 feed(s) synced, 2 new episode(s)'


def test_add_podcast_rejects_blank_url(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts', data={'feed_url': '   '})
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/?')
    assert 'ok=0' in resp.headers['location']


def test_download_last_runs_as_background_job(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        resp = client.post('/podcasts/test_podcast/download-last')
        assert resp.status_code == 303
        job_id = _job_id_from_redirect(resp.headers['location'])
        status = _poll_job(client, job_id)

    assert status['status'] == 'success'
    assert status['podcast_name'] == 'test_podcast'


def test_job_status_unknown_job_is_404(isolated_env):
    client = TestClient(app)
    resp = client.get('/jobs/does-not-exist/status')
    assert resp.status_code == 404


def test_rename_episode_route(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Original', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/episodes/ep-1/rename', data={'custom_title': 'New Name'})
    assert resp.status_code == 303
    assert 'ok=1' in resp.headers['location']

    episode = services.list_episodes('test_podcast').episodes[0]
    assert episode.custom_title == 'New Name'


def test_verify_route(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Original', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/verify')
    assert resp.status_code == 303
    assert 'ok=1' in resp.headers['location']


def test_settings_page_shows_current_templates(isolated_env):
    client = TestClient(app)
    resp = client.get('/settings')
    assert resp.status_code == 200
    from podvault import config
    assert config.DEFAULT_FOLDER_TEMPLATE in resp.text


def test_settings_update_route(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/settings', data={
        'folder_template': '{podcast_name}/{year}',
        'filename_template': '{episode_title}',
    })
    assert resp.status_code == 303
    assert 'ok=1' in resp.headers['location']

    settings = services.get_settings()
    assert settings.folder_template == '{podcast_name}/{year}'


def test_settings_update_route_rejects_bad_template(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/settings', data={
        'folder_template': '{not_a_real_variable}',
        'filename_template': '{episode_title}',
    })
    assert resp.status_code == 303
    assert 'ok=0' in resp.headers['location']


def test_settings_preview_route(isolated_env):
    client = TestClient(app)
    resp = client.post('/settings/preview', data={
        'folder_template': '{podcast_name}/{year}',
        'filename_template': '{episode_title}',
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data['error'] is None
    assert data['folder_path'] == 'sample_podcast/2024'


def test_podcast_detail_shows_schedule_section(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast')
    assert resp.status_code == 200
    assert 'Auto-refresh' in resp.text
    assert 'never' in resp.text.lower()


def test_schedule_update_route(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/schedule', data={
        'interval_hours': '12',
        'auto_download': 'true',
    })
    assert resp.status_code == 303
    assert 'ok=1' in resp.headers['location']

    schedule = services.get_podcast_schedule('test_podcast')
    assert schedule.interval_hours == 12
    assert schedule.auto_download is True


def test_schedule_update_route_disable(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    services.set_podcast_schedule('test_podcast', interval_hours=12, auto_download=True)

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/schedule', data={'interval_hours': '0'})
    assert resp.status_code == 303

    schedule = services.get_podcast_schedule('test_podcast')
    assert schedule.interval_hours is None


def _add_and_download_one(feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)


def test_episode_audio_route_serves_downloaded_file(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1/audio')
    assert resp.status_code == 200
    assert resp.content == b'fake mp3 content'
    assert resp.headers['content-type'] == 'audio/mpeg'


def test_episode_audio_route_supports_range_requests(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1/audio', headers={'Range': 'bytes=0-3'})
    assert resp.status_code == 206
    assert resp.content == b'fake'
    assert resp.headers['content-range'].startswith('bytes 0-3/')


def test_episode_audio_route_404_for_not_downloaded_episode(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1/audio')
    assert resp.status_code == 404


def test_episode_cover_route_404_when_no_image(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1/cover')
    assert resp.status_code == 404


def test_episode_cover_route_serves_podcast_image(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)

    episode = services.list_episodes('test_podcast').episodes[0]
    podcast_folder = Path(episode.saved_path).parent.parent.parent.parent
    (podcast_folder / 'podcast_image.png').write_bytes(b'fake png bytes')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1/cover')
    assert resp.status_code == 200
    assert resp.content == b'fake png bytes'


def test_dashboard_filter_missing_files(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)
    episode = services.list_episodes('test_podcast').episodes[0]
    Path(episode.saved_path).unlink()
    services.verify_files('test_podcast')

    client = TestClient(app)
    resp = client.get('/?filter=Missing files')
    assert resp.status_code == 200
    assert 'test_podcast' in resp.text

    # A missing file means the podcast isn't fully downloaded any more, so it's also "Incomplete"
    # (this used to pass only because a missing schedule column zeroed the counts in tests)
    resp = client.get('/?filter=Incomplete')
    assert resp.status_code == 200
    assert '/podcasts/test_podcast"' in resp.text


def test_podcast_detail_episode_filter(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Pending Episode', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Downloaded Episode', 'published': '2024-01-02'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_last('test_podcast')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast?ep_filter=Downloaded')
    assert resp.status_code == 200
    assert 'Downloaded Episode' in resp.text
    assert 'Pending Episode' not in resp.text


def test_episode_detail_page(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1')
    assert resp.status_code == 200
    assert 'Episode One' in resp.text


def test_episode_detail_page_unknown_episode_redirects(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.get('/podcasts/test_podcast/episodes/does-not-exist')
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/podcasts/test_podcast?')


def test_rename_episode_with_return_to(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Original', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post(
        '/podcasts/test_podcast/episodes/ep-1/rename',
        data={'custom_title': 'New Name', 'return_to': '/podcasts/test_podcast/episodes/ep-1'},
    )
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/podcasts/test_podcast/episodes/ep-1?')


def test_rename_episode_rejects_unsafe_return_to(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Original', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post(
        '/podcasts/test_podcast/episodes/ep-1/rename',
        data={'custom_title': 'New Name', 'return_to': '//evil.example.com'},
    )
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/podcasts/test_podcast?')


def test_storage_page_empty(isolated_env):
    client = TestClient(app)
    resp = client.get('/storage')
    assert resp.status_code == 200
    assert 'never checked' in resp.text


def test_storage_page_shows_largest_podcasts(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app)
    resp = client.get('/storage')
    assert resp.status_code == 200
    assert 'test_podcast' in resp.text


def test_storage_id3_check_runs_as_background_job(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/storage/id3-check')
    assert resp.status_code == 303
    job_id = _job_id_from_redirect(resp.headers['location'])
    status = _poll_job(client, job_id)
    assert status['status'] == 'success'
    assert 'complete' in status['message']

    resp = client.get('/storage')
    assert 'of 1 complete' in resp.text


def test_storage_xml_check_finds_a_wrong_sidecar_and_fix_runs(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    with get_db_connection() as conn:
        audio = Path(conn.execute('SELECT Saved_Path FROM "test_podcast" WHERE id = ?', ('ep-1',)).fetchone()[0])
    audio.with_suffix('.xml').write_text('<rss><channel><item><guid>ep-100</guid></item></channel></rss>')
    client = TestClient(app, follow_redirects=False)
    assert 'Episode XML:' in client.get('/storage').text

    status = _poll_job(client, _job_id_from_redirect(client.post('/storage/xml-check', data=csrf_data(client)).headers['location']))
    assert status['status'] == 'success' and status['message'] == '1 of 1 belong to another episode'
    assert 'action="/storage/xml-fix"' in client.get('/storage').text

    # conftest keeps the suite offline (no feed to fetch), so the fix can only report it
    status = _poll_job(client, _job_id_from_redirect(client.post('/storage/xml-fix', data=csrf_data(client)).headers['location']))
    assert status['status'] == 'success' and status['message'].startswith('0 fixed, 1 no longer in the feed')
    assert 'action="/storage/xml-fix"' not in client.get('/storage').text


def test_storage_integrity_check_runs_as_background_job(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/storage/integrity-check')
    assert resp.status_code == 303
    job_id = _job_id_from_redirect(resp.headers['location'])
    status = _poll_job(client, job_id)
    assert status['status'] == 'success'
    assert 'verified' in status['message']

    resp = client.get('/storage')
    assert 'Integrity (checksums)' in resp.text


def test_storage_lists_corrupt_episodes_by_name(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    with get_db_connection() as conn:
        conn.execute("UPDATE test_podcast SET checksum_status = 'corrupt' WHERE id = 'ep-1'")
        conn.commit()

    client = TestClient(app)
    resp = client.get('/storage')
    assert resp.status_code == 200
    assert 'test_podcast/ep-1' in resp.text
    assert 'Re-download all 1' in resp.text


def test_storage_lists_local_only_episodes_for_review(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    with get_db_connection() as conn:
        conn.execute("UPDATE test_podcast SET in_feed = 0 WHERE id = 'ep-1'")
        conn.commit()

    client = TestClient(app)
    resp = client.get('/storage')
    assert resp.status_code == 200
    assert '1 episode(s) kept after leaving their feed' in resp.text
    assert '/podcasts/test_podcast/episodes/ep-1' in resp.text


def test_storage_redownload_corrupt_fetches_the_file_again(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    with get_db_connection() as conn:
        conn.execute("UPDATE test_podcast SET checksum_status = 'corrupt' WHERE id = 'ep-1'")
        conn.commit()

    client = TestClient(app, follow_redirects=False)
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download) as fetch:
        resp = client.post('/storage/redownload-corrupt')
        assert resp.status_code == 303
        job_id = _job_id_from_redirect(resp.headers['location'])
        status = _poll_job(client, job_id)

    assert status['status'] == 'success'
    assert status['job_type'] == 'download_episode'
    assert fetch.call_count == 1  # the corrupt file on disk is replaced, not kept
    with get_db_connection() as conn:
        assert conn.execute("SELECT checksum_status FROM test_podcast WHERE id = 'ep-1'").fetchone()[0] == 'ok'


def test_storage_redownload_corrupt_with_nothing_corrupt(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/storage/redownload-corrupt')
    assert resp.status_code == 303
    assert 'ok=0' in resp.headers['location']


def test_dashboard_shows_archive_health_stat_card(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    with get_db_connection() as conn:
        conn.execute("UPDATE test_podcast SET checksum_status = 'corrupt' WHERE id = 'ep-1'")
        conn.commit()

    client = TestClient(app)
    resp = client.get('/')
    assert resp.status_code == 200
    assert 'Archive health' in resp.text
    assert '1 corrupt' in resp.text


def test_episode_detail_shows_integrity_and_feed_status(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/episodes/ep-1')
    assert resp.status_code == 200
    assert 'verified' in resp.text
    assert 'in feed' in resp.text


def test_export_podcast_route_returns_manifest(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast/export')
    assert resp.status_code == 200
    assert resp.headers['content-type'] == 'application/json'
    assert 'attachment' in resp.headers['content-disposition']
    data = resp.json()
    assert data['podcast_name'] == 'test_podcast'
    assert data['episode_count'] == 1


def test_export_podcast_route_unknown_podcast_redirects(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.get('/podcasts/does_not_exist/export')
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/storage?')


def test_export_library_route_returns_manifest(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app)
    resp = client.get('/export')
    assert resp.status_code == 200
    data = resp.json()
    assert data['podcast_count'] == 1


def test_podcast_detail_shows_local_only_badge(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-02'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    shrunk_df = feed_df_factory(episodes=[{'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-01-02'}])
    with patch('podvault.services.feeds.collect_data', return_value=shrunk_df):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast')
    assert resp.status_code == 200
    assert 'local only' in resp.text


def test_queue_page_empty(isolated_env):
    client = TestClient(app)
    resp = client.get('/queue')
    assert resp.status_code == 200
    assert 'No downloads in progress' in resp.text


def test_queue_page_shows_running_download_job(isolated_env, feed_df_factory):
    episodes = [
        {'id': f'ep-{i}', 'title': f'Episode {i}', 'published': f'2024-01-{i:02d}'}
        for i in range(1, 4)
    ]
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=episodes)):
        services.add_feed('https://example.com/test_podcast.xml')

    with get_db_connection() as conn:
        jobs_db.create_job(conn, 'job-1', 'download_all', podcast_name='test_podcast')
        jobs_db.mark_job_running(conn, 'job-1')
        jobs_db.update_job_progress(conn, 'job-1', 1, 3, 'Episode 1')

    client = TestClient(app)
    resp = client.get('/queue')
    assert resp.status_code == 200
    assert 'test_podcast' in resp.text
    assert 'job-1'[:8] in resp.text


def test_queue_keeps_up_next_after_batches_of_episodes_are_marked_downloaded(isolated_env, feed_df_factory):
    # Issue #3: 30 pending, the job is on its 22nd (newest first: Episode 9) and the first 20 are already
    # committed as downloaded, so they're no longer pending. Indexing pending by progress ran past the end.
    episodes = [{'id': f'ep-{i}', 'title': f'Episode {i}', 'published': f'2024-01-{i:02d}'} for i in range(1, 31)]
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=episodes)):
        services.add_feed('https://example.com/test_podcast.xml')
    with get_db_connection() as conn:
        conn.execute("UPDATE test_podcast SET status = 'downloaded' WHERE CAST(substr(id, 4) AS INTEGER) > 10")
        conn.commit()
        jobs_db.create_job(conn, 'job-1', 'download_all', podcast_name='test_podcast')
        jobs_db.mark_job_running(conn, 'job-1')
        jobs_db.update_job_progress(conn, 'job-1', 22, 30, 'Episode 9')

    html = TestClient(app).get('/queue').text
    assert '>Episode 9</div>' in html  # the episode it's on, not the last pending one
    assert 'Up next' in html and '8 episode(s)' in html  # Episodes 8 to 1
    assert 'Remove Episode 1 from the queue' in html and 'Remove Episode 9 from the queue' not in html


def test_jobs_active_status_is_null_with_nothing_running(isolated_env):
    client = TestClient(app)
    resp = client.get('/jobs/active/status')
    assert resp.status_code == 200
    assert resp.json() is None


def test_jobs_active_status_returns_most_recent_running_job(isolated_env):
    with get_db_connection() as conn:
        jobs_db.create_job(conn, 'job-1', 'download_all')
        jobs_db.mark_job_running(conn, 'job-1')

    client = TestClient(app)
    resp = client.get('/jobs/active/status')
    assert resp.status_code == 200
    assert resp.json()['id'] == 'job-1'


def _submit_blocking_job(job_type='download_all', podcast_name=None):
    """Submit a real job that blocks until released, so its JobControl stays
    registered in the runner's in-memory `_controls` map — cancel/pause/resume/
    skip only find a control for jobs still tracked there (Fase 22)."""
    started = threading.Event()
    release = threading.Event()

    def target(progress_callback=None, job_control=None):
        started.set()
        release.wait(timeout=2)
        return 'done'

    job_id = get_job_runner().submit(job_type, target, podcast_name=podcast_name)
    assert started.wait(timeout=2)
    return job_id, release


def test_cancel_pause_resume_skip_routes_control_the_running_jobs_control(isolated_env):
    job_id, release = _submit_blocking_job()
    client = TestClient(app, follow_redirects=False)

    resp = client.post(f'/jobs/{job_id}/pause', data=csrf_data(client, {'return_to': '/queue'}))
    assert resp.status_code == 303
    assert 'paused' in resp.headers['location'].lower()
    assert get_job_runner().is_paused(job_id)

    resp = client.post(f'/jobs/{job_id}/resume', data=csrf_data(client, {'return_to': '/queue'}))
    assert resp.status_code == 303
    assert 'resumed' in resp.headers['location'].lower()
    assert not get_job_runner().is_paused(job_id)

    resp = client.post(f'/jobs/{job_id}/skip/ep-1', data=csrf_data(client, {'return_to': '/queue'}))
    assert resp.status_code == 303
    assert get_job_runner().get_control(job_id).should_skip('ep-1')

    resp = client.post(f'/jobs/{job_id}/cancel', data=csrf_data(client, {'return_to': '/queue'}))
    assert resp.status_code == 303
    assert 'stopped' in resp.headers['location'].lower()
    assert get_job_runner().get_control(job_id).is_cancelled()

    release.set()
    status = _poll_job(client, job_id)
    assert status['status'] == 'failed'
    assert status['error'] == 'Cancelled by user'


def test_job_control_routes_report_already_finished_for_unknown_job(isolated_env):
    client = TestClient(app, follow_redirects=False)
    for route in ('cancel', 'pause', 'resume'):
        resp = client.post(f'/jobs/does-not-exist/{route}', data=csrf_data(client))
        assert resp.status_code == 303
        assert 'ok=0' in resp.headers['location']

    resp = client.post('/jobs/does-not-exist/skip/ep-1', data=csrf_data(client))
    assert resp.status_code == 303
    assert 'ok=0' in resp.headers['location']


def test_queue_cancel_all_cancels_active_download_jobs(isolated_env):
    job_id, release = _submit_blocking_job(podcast_name='test_podcast')
    client = TestClient(app, follow_redirects=False)

    resp = client.post('/queue/cancel-all')
    assert resp.status_code == 303
    assert 'ok=1' in resp.headers['location']

    release.set()
    status = _poll_job(client, job_id)
    assert status['status'] == 'failed'
    assert status['error'] == 'Cancelled by user'


def test_queue_cancel_all_with_nothing_active(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/queue/cancel-all')
    assert resp.status_code == 303
    assert 'ok=0' in resp.headers['location']


def test_schedule_page_lists_podcasts(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app)
    resp = client.get('/schedule')
    assert resp.status_code == 200
    assert 'test_podcast' in resp.text
    assert 'scheduler stopped' in resp.text


def test_schedule_page_update_returns_to_schedule(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/schedule', data={
        'interval_hours': '24', 'auto_download': 'true', 'return_to': '/schedule',
    })
    assert resp.status_code == 303
    assert resp.headers['location'].startswith('/schedule?')

    schedule = services.get_podcast_schedule('test_podcast')
    assert schedule.interval_hours == 24


def test_redownload_episode_runs_as_background_job(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    episode = services.list_episodes('test_podcast').episodes[0]
    assert Path(episode.saved_path).exists()

    client = TestClient(app, follow_redirects=False)
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        resp = client.post('/podcasts/test_podcast/episodes/ep-1/redownload', data={'replace': 'true'})
        assert resp.status_code == 303
        job_id = _job_id_from_redirect(resp.headers['location'])
        status = _poll_job(client, job_id)

    assert status['status'] == 'success'


def test_podcast_detail_shows_play_button_only_for_downloaded(isolated_env, feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Downloaded Episode', 'published': '2024-01-01'},
        {'id': 'ep-2', 'title': 'Pending Episode', 'published': '2024-01-02'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_last('test_podcast')

    client = TestClient(app)
    resp = client.get('/podcasts/test_podcast')
    assert resp.status_code == 200
    # Count actual <button> elements, not the JS below that also mentions the class name.
    assert resp.text.count('class="secondary play-button"') == 1


def test_episode_detail_shows_feed_html_description_as_text(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{
        'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01',
        'summary': 'First line.<br /><br />Read <a href="https://example.com">our book</a> &amp; more<script>x()</script>',
    }])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    resp = TestClient(app).get('/podcasts/test_podcast/episodes/ep-1')
    assert resp.status_code == 200
    assert 'Read our book &amp; more' in resp.text
    assert '&lt;br' not in resp.text and '&lt;a href' not in resp.text
    assert '<script>x()' not in resp.text


def test_podcast_detail_shows_full_dates(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': 'Fri, 03 Jan 2025 10:00:00 +0000'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    resp = TestClient(app).get('/podcasts/test_podcast')
    assert '2025-01-03' in resp.text
    assert 'Fri, 03 Ja<' not in resp.text


def test_schedule_page_shows_podcast_display_name(isolated_env, feed_df_factory):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-01-01', 'author_raw': 'The Test Show'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    resp = TestClient(app).get('/schedule')
    assert resp.status_code == 200
    assert 'The Test Show' in resp.text


def test_return_to_cannot_redirect_to_another_site(isolated_env):
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/verify', data={'return_to': '/\\evil.example.com'})
    assert resp.status_code == 303
    assert 'evil.example.com' not in resp.headers['location']


def test_podcast_page_repoints_its_feed_url(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    client = TestClient(app, follow_redirects=False)
    assert 'action="/podcasts/test_podcast/feed-url"' in client.get('/podcasts/test_podcast').text

    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        resp = client.post('/podcasts/test_podcast/feed-url', data=csrf_data(client, {'feed_url': 'https://new.example.com/feed.xml'}))
        assert resp.status_code == 303
        status = _poll_job(client, _job_id_from_redirect(resp.headers['location']))

    assert status['status'] == 'success'
    with get_db_connection() as conn:
        assert conn.execute("SELECT rss_feed_url FROM summary WHERE name = 'test_podcast'").fetchone()[0] == 'https://new.example.com/feed.xml'


def test_redownload_of_an_archived_episode_needs_replace(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/episodes/ep-1/redownload')

    assert resp.status_code == 303
    params = parse_qs(urlparse(resp.headers['location']).query)
    assert params['ok'] == ['0'] and 'job_id' not in params
    assert 'already archived' in params['msg'][0]


def test_redownload_of_a_missing_episode_needs_no_confirmation(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    Path(services.list_episodes('test_podcast').episodes[0].saved_path).unlink()
    services.verify_files('test_podcast')  # marks it missing

    client = TestClient(app, follow_redirects=False)
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        resp = client.post('/podcasts/test_podcast/episodes/ep-1/redownload')
        assert _poll_job(client, _job_id_from_redirect(resp.headers['location']))['status'] == 'success'


def test_remove_podcast_route(isolated_env, feed_df_factory, mock_download):
    _add_and_download_one(feed_df_factory, mock_download)
    audio = Path(services.list_episodes('test_podcast').episodes[0].saved_path)

    client = TestClient(app, follow_redirects=False)
    resp = client.post('/podcasts/test_podcast/remove', data={'delete_files': 'true'})

    assert resp.status_code == 303
    assert urlparse(resp.headers['location']).path == '/'
    assert not audio.exists()
    assert not services.list_podcasts().podcasts


def test_add_podcast_route_refuses_a_second_url_for_the_same_show(isolated_env, feed_df_factory):
    first = feed_df_factory(podcast_name='my_show')
    with patch('podvault.services.feeds.collect_data', return_value=first):
        services.add_feed('https://a.example.com/show.xml')
    again = feed_df_factory(podcast_name='my_show')
    again.attrs['rss_feed_url'] = 'https://b.example.com/show.xml'

    client = TestClient(app, follow_redirects=False)
    with patch('podvault.services.feeds.collect_data', return_value=again):
        resp = client.post('/podcasts', data={'feed_url': 'https://b.example.com/show.xml'})
        status = _poll_job(client, _job_id_from_redirect(resp.headers['location']))

    assert status['status'] == 'failed'
    assert 'already in your library' in status['error']


URL_GUID = 'https://example.com/update/ep-1?x=2&y=3'


def _add_url_guid_podcast(feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': URL_GUID, 'title': 'Episode One', 'published': '2024-01-01'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)


def test_episodes_whose_guid_is_a_url_are_reachable(isolated_env, feed_df_factory, mock_download):
    """Feeds often use a URL as the GUID; its "/", "?" and "&" must survive the episode routes."""
    from urllib.parse import quote
    import re
    _add_url_guid_podcast(feed_df_factory, mock_download)
    client = TestClient(app, follow_redirects=False)

    # The podcast page links to the episode page, and that link works
    page = client.get('/podcasts/test_podcast').text
    href = re.search(r'href="(/podcasts/test_podcast/episodes/[^"]+)"', page).group(1)
    resp = client.get(href)
    assert resp.status_code == 200 and 'Episode One' in resp.text

    encoded = quote(URL_GUID, safe='')  # what the player's encodeURIComponent sends
    assert client.get(f'/podcasts/test_podcast/episodes/{encoded}/audio').content == b'fake mp3 content'
    assert client.get(f'/podcasts/test_podcast/episodes/{encoded}/cover').status_code == 404  # no cover, but routed

    resp = client.post(f'/podcasts/test_podcast/episodes/{encoded}/rename', data=csrf_data(client, {'custom_title': 'Renamed'}))
    assert parse_qs(urlparse(resp.headers['location']).query)['ok'] == ['1']
    assert services.get_episode('test_podcast', URL_GUID).custom_title == 'Renamed'

    resp = client.post(f'/podcasts/test_podcast/episodes/{encoded}/redownload', data=csrf_data(client))
    assert 'already archived' in parse_qs(urlparse(resp.headers['location']).query)['msg'][0]


def test_library_health_line_tells_the_archive_state(isolated_env, feed_df_factory, mock_download):
    client = TestClient(app)
    empty = client.get('/').text
    assert 'id="add-podcast" open' in empty and 'Archive health' not in empty  # nothing to report yet

    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    page = client.get('/').text
    assert 'Nothing downloaded yet' in page and 'id="add-podcast" open' not in page  # collapsed once there's a library

    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_last('test_podcast')
    assert 'Not checked yet' in client.get('/').text

    def check_integrity():  # the Library's own button, through the job queue like in the app
        resp = TestClient(app, follow_redirects=False).post('/storage/integrity-check', data={'return_to': '/'})
        assert urlparse(resp.headers['location']).path == '/'
        _poll_job(client, _job_id_from_redirect(resp.headers['location']))

    check_integrity()
    page = client.get('/').text
    assert 'Archive intact' in page and 'checksums last checked' in page

    downloaded = next(e for e in services.list_episodes('test_podcast').episodes if e.status == 'downloaded')
    Path(downloaded.saved_path).write_bytes(b'tampered')
    check_integrity()
    page = client.get('/').text
    assert '1 corrupt file' in page and 'Fix in Storage' in page


def test_queue_shows_a_running_batch_of_single_episodes_without_up_next(isolated_env, feed_df_factory):
    """Auto-download's new episodes run as download_episode; the Queue must show them, not "nothing in progress"."""
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    with get_db_connection() as conn:
        jobs_db.create_job(conn, 'batch-1', 'download_episode', podcast_name='test_podcast')
        jobs_db.mark_job_running(conn, 'batch-1')
        jobs_db.update_job_progress(conn, 'batch-1', 0, 2, "Downloading episode 1 of 2 of 'test_podcast'")

    html = TestClient(app).get('/queue').text
    assert 'No downloads in progress' not in html
    assert 'Downloading episode 1 of 2' in html
    assert 'Up next' not in html  # it isn't working through the whole pending list
    assert '~~' not in html and '~—' not in html


def test_queue_can_fold_a_podcast_and_skip_an_episode_whose_id_is_a_url(isolated_env, feed_df_factory):
    import re
    episodes = [{'id': f'https://ex.com/{i}?p=1', 'title': f'Episode {i}', 'published': f'2024-01-0{i}'} for i in (1, 2, 3)]
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=episodes)):
        services.add_feed('https://example.com/test_podcast.xml')
    job_id, release = _submit_blocking_job(podcast_name='test_podcast')
    client = TestClient(app, follow_redirects=False)
    try:
        html = client.get('/queue').text
        assert '1 running' in html and 'estimated speed' not in html
        assert re.search(r'<details class="up-next" data-podcast="test_podcast" open', html)

        skip_url = re.search(r'action="(/jobs/[^"]+/skip/[^"]+)"', html).group(1)
        assert client.post(skip_url, data=csrf_data(client)).status_code == 303
        assert get_job_runner().get_control(job_id).should_skip('https://ex.com/2?p=1')
    finally:
        release.set()
        _poll_job(client, job_id)


def test_the_floating_notice_has_no_cancel_and_activity_stops_jobs_instead(isolated_env):
    client = TestClient(app, follow_redirects=False)
    assert 'job-strip-cancel' not in client.get('/').text
    assert 'id="job-notice"' in client.get('/settings').text

    with get_db_connection() as conn:
        jobs_db.create_job(conn, 'sync-1', 'add_feed')  # a sync can't be stopped halfway: no button
        jobs_db.create_job(conn, 'check-1', 'integrity_check')
    html = client.get('/activity').text
    assert 'action="/jobs/check-1/cancel"' in html and 'action="/jobs/sync-1/cancel"' not in html


def test_queue_and_library_follow_a_running_download(isolated_env, feed_df_factory):
    """The pages refresh themselves (issue #7): what they ask for has to be current in the middle of a bulk download."""
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    client = TestClient(app)
    halfway, go_on = threading.Event(), threading.Event()

    def chunks(chunk_size):
        yield b'x' * 1024
        halfway.set()
        assert go_on.wait(timeout=5)
        yield b'x' * 3072

    def get(url, **kwargs):
        body = chunks if 'ep-1' in url else (lambda chunk_size: iter([b'x' * 4096]))  # ep-2 is newer: it goes first
        return MagicMock(headers={'Content-Length': '4096'}, is_redirect=False, iter_content=body)

    before = client.get('/jobs/active/status').headers['x-jobs-revision']
    with patch('podvault.download.downloader.requests.get', side_effect=get):
        job_id = get_job_runner().submit('download_all', services.download_all, 'test_podcast',
                                         podcast_name='test_podcast', require_confirmation=False)
        try:
            assert halfway.wait(timeout=5)
            queue, library = client.get('/queue').text, client.get('/').text
            middle = client.get(f'/jobs/{job_id}/status').headers['x-jobs-revision']
        finally:
            go_on.set()
        _poll_job(client, job_id)

    assert 'this episode: 1.0 KB of 4.0 KB · 25%' in queue
    assert '<span class="mono">1</span> of <span class="mono">2</span> episodes downloaded' in library
    assert len({before, middle, client.get('/jobs/active/status').headers['x-jobs-revision']}) == 3
    assert 'this episode' not in client.get('/queue').text


def test_only_queue_library_and_activity_refresh_themselves(isolated_env):
    client = TestClient(app)
    assert client.get('/queue').text.count(' data-live="always"') == 2  # the subtitle and the content
    assert client.get('/').text.count(' data-live="jobs"') == 2
    assert client.get('/activity').text.count(' data-live="jobs"') == 2  # a stopped job shows as stopped
    assert ' data-live="' not in client.get('/settings').text
    # Search results come from Apple: refreshing must not ask again and again
    with patch('podvault.services.feeds.search_apple_podcasts', return_value=[]):
        assert ' data-live="' not in client.get('/?find=planet').text


def test_page_links_show_the_ends_and_the_pages_around_the_current_one():
    from podvault.web.routes import _page_links
    assert _page_links(1, 3) == [1, 2, 3]
    assert _page_links(1, 18) == [1, 2, 3, None, 18]
    assert _page_links(9, 18) == [1, None, 7, 8, 9, 10, 11, None, 18]
    assert _page_links(18, 18) == [1, None, 16, 17, 18]


def test_podcast_pages_link_to_first_last_and_numbers_keeping_the_filter(isolated_env, feed_df_factory):
    import re
    episodes = [{'id': f'ep-{i}', 'title': f'Episode {i}', 'published': '2024-01-01'} for i in range(1, 152)]  # 4 pages
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory(episodes=episodes)):
        services.add_feed('https://example.com/test_podcast.xml')

    def links(page):
        html = TestClient(app).get(f'/podcasts/test_podcast?page={page}&ep_filter=Pending').text
        assert re.findall(r'aria-label="Page (\d+) of 4" aria-current="page"', html) == [str(page)]
        return {label: target for target, label in
                re.findall(r'href="/podcasts/test_podcast\?ep_filter=Pending&(?:amp;)?page=(\d+)"[^>]*aria-label="([^"]+)"', html)}

    assert links(2) == {'First page': '1', 'Previous page': '1', 'Next page': '3', 'Last page': '4',
                        **{f'Page {n} of 4': str(n) for n in range(1, 5)}}
    assert 'First page' not in links(1) and 'Last page' not in links(4)


def test_interval_set_from_the_cli_shows_as_the_checked_choice(isolated_env, feed_df_factory):
    """Without a checked interval the form can't be submitted, so auto-download couldn't be changed (issue #5)."""
    import re
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    client = TestClient(app)

    for hours, label in ((3, '3h (custom)'), (1, '1h')):
        services.set_podcast_schedule('test_podcast', interval_hours=hours, auto_download=False)
        for url in ('/schedule', '/podcasts/test_podcast'):
            html = client.get(url).text
            checked = re.findall(r'name="interval_hours" id="([^"]+)" value="(\d+)" checked', html)
            assert [value for _, value in checked] == [str(hours)], url
            assert f'for="{checked[0][0]}"' in html and f'>{label}</label>' in html
            assert ('(custom)' in html) == (hours == 3)


def _schedule_library(feed_df_factory):
    from podvault.database.scheduling import mark_checked
    for name, hours, auto in (('b_show', 24, False), ('a_show', None, True), ('c_show', 3, True)):
        df = feed_df_factory(podcast_name=name)
        with patch('podvault.services.feeds.collect_data', return_value=df):
            services.add_feed(f'https://example.com/{name}.xml')
        services.set_podcast_schedule(name, interval_hours=hours, auto_download=auto)
    with get_db_connection() as conn:
        mark_checked(conn, 'c_show')


def test_schedule_sorts_by_every_column(isolated_env, feed_df_factory):
    import re
    _schedule_library(feed_df_factory)

    def order(query):
        html = TestClient(app).get(f'/schedule{query}').text
        return [name[0] for name in re.findall(r'class="bulk-pick" name="podcast" value="(\w+)"', html)]

    assert order('') == order('?sort=nonsense') == ['a', 'b', 'c']
    assert order('?sort=podcast&desc=1') == ['c', 'b', 'a']
    assert order('?sort=interval') == ['c', 'b', 'a']         # 3h, 24h, off
    assert order('?sort=interval&desc=1') == ['a', 'b', 'c']
    assert order('?sort=auto') == ['a', 'c', 'b']             # on first; by name among equals
    assert order('?sort=last') == ['a', 'b', 'c']             # never checked first
    assert order('?sort=next') == ['b', 'c', 'a']             # due now, in 3h, off
    html = TestClient(app).get('/schedule?sort=next&desc=1').text
    assert 'value="/schedule?sort=next&amp;desc=1"' in html   # changing a row comes back to the same order


def test_bulk_schedule_changes_only_what_was_chosen_on_the_selected_podcasts(isolated_env, feed_df_factory):
    _schedule_library(feed_df_factory)
    client = TestClient(app, follow_redirects=False)

    def apply(**data):
        resp = client.post('/schedule/bulk', data=csrf_data(client, {
            'interval_hours': '', 'auto_download': '', 'return_to': '/schedule?sort=next&desc=0', **data}))
        assert resp.status_code == 303 and resp.headers['location'].startswith('/schedule?sort=next&desc=0&msg=')
        return (parse_qs(urlparse(resp.headers['location']).query)['ok'] == ['1'],
                {s.podcast_name[0]: (s.interval_hours, s.auto_download) for s in services.list_schedules()})

    before = {'a': (None, True), 'b': (24, False), 'c': (3, True)}
    assert apply(interval_hours='6') == (False, before)                      # nothing selected
    assert apply(podcast=['a_show', 'b_show']) == (False, before)            # nothing to change
    assert apply(podcast=['a_show', 'b_show'], interval_hours='6') == (True, {'a': (6, True), 'b': (6, False), 'c': (3, True)})
    assert apply(podcast=['b_show', 'c_show'], auto_download='false') == (True, {'a': (6, True), 'b': (6, False), 'c': (3, False)})
    assert apply(podcast=['a_show'], interval_hours='0') == (True, {'a': (None, True), 'b': (6, False), 'c': (3, False)})


def test_every_page_has_one_h1_a_main_landmark_and_a_skip_link(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    client = TestClient(app)
    for path in ('/', '/podcasts/test_podcast', '/queue', '/schedule', '/activity', '/storage', '/settings', '/search?q=x'):
        html = client.get(path).text
        assert html.count('<h1') == 1, path
        assert '<main id="main"' in html and '<nav class="sidebar-nav" aria-label="Main">' in html, path
        assert '<a href="#main" class="skip-link">' in html, path


def test_schedule_rows_save_with_a_button_not_on_every_change(isolated_env, feed_df_factory):
    # Submitting on `change` saved every pill the arrow keys passed through (WCAG 3.2.2)
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    html = TestClient(app).get('/schedule').text
    assert 'class="btn-sm sched-save" hidden' in html
    assert 'form.submit()' not in html


def test_covers_come_from_the_archive_once_downloaded(isolated_env, feed_df_factory):
    df = feed_df_factory()
    df.attrs['podcast_image_url'] = 'https://cdn.example.com/art.jpg'
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    client = TestClient(app)
    pages = ('/', '/podcasts/test_podcast', '/schedule', '/search?q=test')
    for path in pages:
        assert 'https://cdn.example.com/art.jpg' in client.get(path).text, path

    folder = isolated_env / 'downloads' / 'test_podcast'
    folder.mkdir(parents=True)
    (folder / 'podcast_image.jpg').write_bytes(b'\xff\xd8\xff')
    for path in pages:
        html = client.get(path).text
        assert 'https://cdn.example.com/art.jpg' not in html and 'src="/podcasts/test_podcast/feed/cover"' in html, path
    assert client.get('/podcasts/test_podcast/feed/cover').status_code == 200
    # Covers are often 3000 px: list pages load them lazily (60 podcasts: 41.5 MB -> 13.8 MB on first load)
    for path in ('/', '/schedule', '/search?q=test'):
        assert 'src="/podcasts/test_podcast/feed/cover" alt="" loading="lazy"' in client.get(path).text, path


def test_cover_route_stays_inside_the_downloads_folder(isolated_env):
    # %2E%2E reaches the route as "..": the folder's parent must not be searched for podcast_image.*
    (isolated_env / 'downloads').mkdir()
    (isolated_env / 'podcast_image.jpg').write_bytes(b'outside')
    assert TestClient(app).get('/podcasts/%2E%2E/feed/cover').status_code == 404
