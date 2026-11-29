"""Low disk space (1.5.0 T8): warn once, don't start new downloads, don't queue auto-downloads, show it in the UI."""

from collections import namedtuple
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from podvault import config, services
from podvault.services import storage

GB = 1024 ** 3
Usage = namedtuple('Usage', 'total used free')


@pytest.fixture
def disk(monkeypatch):
    """disk(free_gb): pretend the downloads disk has that much free space."""
    monkeypatch.setattr(config, 'MIN_FREE_GB', 5)
    monkeypatch.setattr(storage, '_low_disk_notified', False)
    state = {}
    monkeypatch.setattr(storage.shutil, 'disk_usage', lambda path: Usage(500 * GB, 0, int(state['free'] * GB)))
    def set_free(free_gb):
        state['free'] = free_gb
    return set_free


def _add_podcast(feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        assert services.add_feed('https://example.com/test_podcast.xml').success


def test_low_disk_reports_free_space_only_below_the_threshold(isolated_env, disk, monkeypatch):
    disk(20)
    assert storage.low_disk() is None
    disk(2.5)
    assert storage.low_disk() == int(2.5 * GB)
    monkeypatch.setattr(config, 'MIN_FREE_GB', 0)  # 0 turns the check off
    assert storage.low_disk() is None


def test_notifies_once_per_drop_below_the_threshold(isolated_env, disk):
    with patch('podvault.services.storage.notify') as sent:
        disk(2); storage.low_disk(); storage.low_disk(); storage.low_disk()
        assert sent.call_count == 1 and sent.call_args.args[0] == 'low_disk'
        disk(50); storage.low_disk()   # space freed: armed again
        disk(1); storage.low_disk()
        assert sent.call_count == 2


def test_fresh_install_without_downloads_folder_still_checks(isolated_env, disk, monkeypatch):
    monkeypatch.setattr(config, 'DOWNLOADS_FOLDER', str(isolated_env / 'not' / 'created' / 'yet'))
    disk(1)
    assert storage.low_disk() == 1 * GB


@pytest.mark.parametrize('start', [
    lambda: services.download_all('test_podcast', require_confirmation=False),
    lambda: services.download_last('test_podcast'),
    lambda: services.download_episode('test_podcast', 'ep-1'),
    lambda: services.redownload_episodes('test_podcast', ['ep-1', 'ep-2']),
])
def test_downloads_do_not_start_when_disk_is_low(isolated_env, feed_df_factory, disk, start):
    _add_podcast(feed_df_factory)
    disk(1)
    with patch('podvault.download.downloader._download_with_retry') as fetch:
        result = start()
    assert not result.success and 'PODVAULT_MIN_FREE_GB' in result.error
    fetch.assert_not_called()


def test_downloads_run_normally_with_enough_space(isolated_env, feed_df_factory, disk, mock_download):
    _add_podcast(feed_df_factory)
    disk(100)
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        assert services.download_episode('test_podcast', 'ep-1').success


def test_scheduler_skips_auto_download_on_low_disk(isolated_env, feed_df_factory, disk):
    from podvault.database.connection import get_db_connection
    _add_podcast(feed_df_factory)
    services.set_podcast_schedule('test_podcast', interval_hours=6, auto_download=True)
    disk(1)
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()), \
            patch('podvault.services.scheduling.get_job_runner') as runner:
        outcome = services.run_due_checks().checked[0]
    assert outcome.success and not outcome.auto_download_triggered
    runner.return_value.submit.assert_not_called()  # no job that would only fail
    with get_db_connection() as conn:
        message = conn.execute("SELECT message FROM jobs WHERE job_type = 'scheduled_sync' ORDER BY created_at DESC").fetchone()[0]
    assert 'auto-download skipped: low disk space' in message


@pytest.mark.parametrize('path', ['/', '/storage'])
def test_banner_shows_only_when_disk_is_low(isolated_env, disk, path):
    from podvault.web.app import app
    client = TestClient(app)
    disk(100)
    assert 'Low disk space' not in client.get(path).text
    disk(2)
    html = client.get(path).text
    assert 'Low disk space' in html and '2.0 GB free' in html and '5 GB minimum' in html
