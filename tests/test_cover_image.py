"""Episode cover art keeps the episode's full base name, even when the title has dots."""

from unittest.mock import MagicMock, patch

from podvault.download.downloader import _download_image


def test_cover_name_is_not_cut_at_a_dot_in_the_title(tmp_path):
    response = MagicMock(headers={'Content-Type': 'image/jpeg'}, is_redirect=False)
    response.iter_content.return_value = [b'img']
    with patch('podvault.download.downloader.requests.get', return_value=response):
        assert _download_image('https://example.com/c', tmp_path / 'Ep. 5 - The U.S. story - pod')

    assert [p.name for p in tmp_path.iterdir()] == ['Ep. 5 - The U.S. story - pod.jpg']
