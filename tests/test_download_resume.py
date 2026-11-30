"""A download that breaks off must never leave a file at the final path (it would later count as downloaded)."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from podvault.download import downloader


def test_interrupted_download_leaves_no_file(tmp_path):
    def broken_stream(chunk_size):
        yield b'first half'
        raise requests.exceptions.ChunkedEncodingError('connection dropped')

    response = MagicMock(headers={}, is_redirect=False, iter_content=broken_stream)
    target = tmp_path / 'episode.mp3'

    with patch('podvault.download.downloader.requests.get', return_value=response), \
         patch('podvault.download.downloader.time.sleep'):
        with pytest.raises(requests.RequestException):
            downloader._download_with_retry('https://example.com/ep.mp3', target)

    assert list(tmp_path.iterdir()) == []  # neither episode.mp3 nor a leftover episode.mp3.part


def test_complete_download_lands_at_final_path(tmp_path):
    response = MagicMock(headers={}, is_redirect=False, iter_content=lambda chunk_size: iter([b'whole file']))
    target = tmp_path / 'episode.mp3'

    with patch('podvault.download.downloader.requests.get', return_value=response):
        downloader._download_with_retry('https://example.com/ep.mp3', target)

    assert target.read_bytes() == b'whole file'
    assert list(tmp_path.iterdir()) == [target]


def test_failed_episode_keeps_the_batch_of_earlier_successes(isolated_env, feed_df_factory, mock_download):
    from podvault import services

    df = feed_df_factory(episodes=[
        {'id': 'ep-new', 'title': 'Newer', 'published': '2024-01-08'},
        {'id': 'ep-old', 'title': 'Older', 'published': '2024-01-01'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')

    def first_ok_then_network_error(url, file_path):
        if 'ep-old' in url:
            raise requests.ConnectionError('network down')
        mock_download(url, file_path)

    with patch('podvault.download.downloader._download_with_retry', side_effect=first_ok_then_network_error), \
         patch('podvault.download.downloader.time.sleep'):
        services.download_all('test_podcast', require_confirmation=False)

    statuses = {e.episode_id: e.status for e in services.list_episodes('test_podcast').episodes}
    assert statuses == {'ep-new': 'downloaded', 'ep-old': 'not downloaded'}


def test_connection_dropped_mid_stream_is_retried(tmp_path):
    def broken_stream(chunk_size):
        yield b'first half'
        raise requests.exceptions.ChunkedEncodingError('connection dropped')

    broken = MagicMock(headers={}, is_redirect=False, iter_content=broken_stream)
    whole = MagicMock(headers={}, is_redirect=False, iter_content=lambda chunk_size: iter([b'whole file']))
    target = tmp_path / 'episode.mp3'

    with patch('podvault.download.downloader.requests.get', side_effect=[broken, whole]), \
         patch('podvault.download.downloader.time.sleep'):
        downloader._download_with_retry('https://example.com/ep.mp3', target)

    assert target.read_bytes() == b'whole file'


def test_feed_audio_on_the_local_network_is_refused(tmp_path, monkeypatch):
    """SSRF: a feed's enclosure (or a redirect from it) must not make PodVault fetch from your own network."""
    import pytest
    from podvault import config
    from podvault.download.downloader import BlockedAddress, _download_with_retry
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', False)

    with patch('podvault.download.downloader.requests.get') as get:
        for url in ('http://127.0.0.1:8080/admin', 'http://192.168.1.1/x.mp3', 'http://localhost/x.mp3', 'file:///etc/passwd'):
            with pytest.raises(BlockedAddress):
                _download_with_retry(url, tmp_path / 'x.mp3')
        get.assert_not_called()  # refused before any request

        # A public URL that redirects to a private address is refused at the redirect
        redirect = MagicMock(is_redirect=True, headers={'Location': 'http://10.0.0.5/secret.mp3'})
        get.return_value = redirect
        with pytest.raises(BlockedAddress):
            _download_with_retry('https://cdn.example.com/ep.mp3', tmp_path / 'x.mp3')
        assert get.call_count == 1
    assert not (tmp_path / 'x.mp3').exists()


def test_feed_audio_follows_public_redirects(tmp_path):
    redirect = MagicMock(is_redirect=True, headers={'Location': '/real/ep.mp3'})
    final = MagicMock(headers={}, is_redirect=False, iter_content=lambda chunk_size: iter([b'audio']))
    with patch('podvault.download.downloader.requests.get', side_effect=[redirect, final]) as get:
        from podvault.download.downloader import _download_with_retry
        _download_with_retry('https://tracker.example.com/ep.mp3', tmp_path / 'ep.mp3')
    assert get.call_args_list[1].args[0] == 'https://tracker.example.com/real/ep.mp3'
    assert (tmp_path / 'ep.mp3').read_bytes() == b'audio'


def test_private_audio_is_allowed_when_private_feeds_are(tmp_path, monkeypatch):
    from podvault import config
    from podvault.download.downloader import _download_with_retry
    monkeypatch.setattr(config, 'ALLOW_PRIVATE_FEEDS', True)
    final = MagicMock(headers={}, is_redirect=False, iter_content=lambda chunk_size: iter([b'nas audio']))
    with patch('podvault.download.downloader.requests.get', return_value=final):
        _download_with_retry('http://192.168.1.10/ep.mp3', tmp_path / 'ep.mp3')
    assert (tmp_path / 'ep.mp3').read_bytes() == b'nas audio'
