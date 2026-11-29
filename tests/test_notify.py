"""Notifications (services/notify.py): ntfy and webhook targets, and the events that trigger them."""

from unittest.mock import MagicMock, patch

import pytest
import requests
from fastapi.testclient import TestClient

from conftest import csrf_data
from podvault import config, services
from podvault.jobs import JobRunner
from podvault.services import notify
from podvault.services.results import DownloadResult


@pytest.fixture
def targets(monkeypatch):
    def set_targets(ntfy=None, token=None, webhook=None):
        monkeypatch.setattr(config, 'NTFY_URL', ntfy)
        monkeypatch.setattr(config, 'NTFY_TOKEN', token)
        monkeypatch.setattr(config, 'WEBHOOK_URL', webhook)
    set_targets()
    return set_targets


def test_nothing_is_sent_without_targets(targets):
    with patch('podvault.services.notify.requests.post') as post:
        assert notify.notify('test', 'T', 'M') is False
    post.assert_not_called()


def test_ntfy_gets_a_json_message_with_utf8_title_priority_tags_and_token(targets):
    targets(ntfy='https://ntfy.example.com/sub/my-topic-7f3a', token='tk_123')
    with patch('podvault.services.notify.requests.post') as post:
        assert notify.notify('job_failed', 'Café Économie failed', 'msg', priority='high')
    url = post.call_args.args[0]
    kwargs = post.call_args.kwargs
    assert url == 'https://ntfy.example.com/sub/'  # JSON publishing: server root, topic in the body
    assert kwargs['json'] == {'topic': 'my-topic-7f3a', 'title': 'Café Économie failed', 'message': 'msg',
                              'priority': 4, 'tags': ['warning']}
    assert kwargs['headers'] == {'Authorization': 'Bearer tk_123'}
    assert kwargs['timeout'] == notify.TIMEOUT_SECONDS


def test_webhook_gets_a_json_event(targets):
    targets(webhook='http://homeassistant.local:8123/api/webhook/abc')
    with patch('podvault.services.notify.requests.post') as post:
        assert notify.notify('feed_moved', 'Moved', 'now at X', podcast='my_show')
    assert post.call_args.kwargs['json'] == {'app': 'PodVault', 'event': 'feed_moved', 'title': 'Moved',
                                             'message': 'now at X', 'podcast': 'my_show'}


def test_both_targets_get_it_and_a_failing_one_never_raises(targets):
    targets(ntfy='https://ntfy.sh/t', webhook='https://hooks.example.com/x')
    ok = MagicMock(); ok.raise_for_status.return_value = None
    with patch('podvault.services.notify.requests.post', side_effect=[requests.ConnectionError('down'), ok]) as post:
        assert notify.notify('test', 'T', 'M') is False  # one target failed
    assert post.call_count == 2  # the second target was still tried


# --- Background jobs ---

def _run_job(result=None, raises=None, cancel=False, job_type='download_all'):
    runner = JobRunner(max_workers=1)
    try:
        def target(progress_callback=None, job_control=None):
            if cancel:
                job_control.cancel()
            if raises:
                raise raises
            return result
        with patch('podvault.services.notify.notify') as sent:
            runner.submit(job_type, target, podcast_name='my_show')
            runner.shutdown(wait=True)
        return sent
    finally:
        runner.shutdown(wait=True)


def test_download_job_with_new_episodes_notifies(isolated_env):
    sent = _run_job(DownloadResult(success=True, downloaded=3, total=3))
    assert sent.call_args.args[0] == 'episodes_downloaded'
    assert '3' in sent.call_args.args[1] and sent.call_args.kwargs['podcast'] == 'my_show'


def test_download_job_with_nothing_new_is_quiet(isolated_env):
    assert not _run_job(DownloadResult(success=True, downloaded=0, total=0)).called


def test_failed_and_crashed_jobs_notify(isolated_env):
    failed = _run_job(DownloadResult(success=False, error='disk full'))
    assert failed.call_args.args[0] == 'job_failed' and 'disk full' in failed.call_args.args[2]
    crashed = _run_job(raises=RuntimeError('boom'), job_type='add_feed')
    assert crashed.call_args.args[0] == 'job_failed' and 'boom' in crashed.call_args.args[2]


def test_cancelled_job_is_quiet(isolated_env):
    assert not _run_job(DownloadResult(success=True, downloaded=2, total=5), cancel=True).called


# --- Other events ---

def test_scheduled_sync_failure_notifies(isolated_env, feed_df_factory):
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    services.set_podcast_schedule('test_podcast', interval_hours=6, auto_download=False)
    empty = feed_df_factory().iloc[0:0]
    empty.attrs['fetch_error'] = 'the server answered HTTP 503'
    with patch('podvault.services.feeds.collect_data', return_value=empty), \
            patch('podvault.services.scheduling.notify') as sent:
        services.run_due_checks()
    assert sent.call_args.args[0] == 'job_failed' and 'HTTP 503' in sent.call_args.args[2]


def test_integrity_check_finding_corrupt_files_notifies(isolated_env, feed_df_factory, mock_download):
    from podvault.database.connection import get_db_connection
    with patch('podvault.services.feeds.collect_data', return_value=feed_df_factory()):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_episode('test_podcast', 'ep-1')
    with get_db_connection() as conn:  # the stored checksum no longer matches the file
        conn.execute("UPDATE test_podcast SET Checksum = ? WHERE id = 'ep-1'", ('0' * 64,))
        conn.commit()
    with patch('podvault.services.integrity.notify') as sent:
        services.run_integrity_check()
    assert sent.call_args.args[0] == 'corrupt_files'


# --- Settings page ---

def test_settings_never_shows_the_notification_urls(isolated_env, targets):
    from podvault.web.app import app
    targets(ntfy='https://ntfy.sh/secret-topic-name', token='tk_secret', webhook='https://hooks.example.com/secret')
    html = TestClient(app).get('/settings').text
    assert 'secret' not in html
    assert 'Send test notification' in html


def test_test_button_sends_and_reports(isolated_env, targets):
    from podvault.web.app import app
    client = TestClient(app, follow_redirects=False)
    resp = client.post('/settings/test-notification', data=csrf_data(client))
    assert 'ok=0' in resp.headers['location']  # nothing configured
    targets(ntfy='https://ntfy.sh/t')
    with patch('podvault.services.notify.requests.post') as post:
        resp = client.post('/settings/test-notification', data=csrf_data(client))
    assert post.called and 'ok=1' in resp.headers['location']


def test_feed_urls_in_notifications_are_reduced_to_their_host(targets):
    # Private feeds carry their access token in the URL; ntfy.sh topics are readable by anyone who knows the name
    targets(ntfy='https://ntfy.sh/t', webhook='https://hooks.example.com/x')
    with patch('podvault.services.notify.requests.post') as post:
        notify.notify('job_failed', 'Add feed failed',
                      "https://www.patreon.com/rss/show?auth=SECRET123: Couldn't read the feed; "
                      "now at https://x.supercast.com/feeds/TOKEN456/rss and https://ok.example.com/",
                      podcast='show')
    for call in post.call_args_list:
        body = str(call.kwargs['json'])
        assert 'SECRET123' not in body and 'TOKEN456' not in body
        assert 'https://www.patreon.com/…' in body and 'https://x.supercast.com/…' in body
        assert 'https://ok.example.com' in body
