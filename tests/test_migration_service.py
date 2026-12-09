"""
Tests for `services.migrate_layout`. Since the app only ever writes the
current year/month/label folder layout now, an "old layout" file is
simulated by manually moving a freshly-downloaded episode's folder up one
level (dropping the month component) — mirroring what real leftover
files from before Fase 1 look like.
"""

from pathlib import Path
from unittest.mock import patch

from podvault import config, services
from podvault.database.connection import get_db_connection


def _download_one(feed_df_factory, mock_download):
    df = feed_df_factory(episodes=[{'id': 'ep-1', 'title': 'Episode One', 'published': '2024-03-07'}])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)
    return services.list_episodes('test_podcast').episodes[0]


def _simulate_old_layout(episode):
    """Move `downloads/podcast/year/month/label/` to `downloads/podcast/year/label/`."""
    current_folder = Path(episode.saved_path).parent
    month_folder = current_folder.parent
    year_folder = month_folder.parent
    legacy_folder = year_folder / current_folder.name
    current_folder.rename(legacy_folder)

    legacy_saved_path = legacy_folder / Path(episode.saved_path).name
    with get_db_connection(config.DB_PATH) as conn:
        conn.execute("UPDATE test_podcast SET Saved_Path = ? WHERE id = 'ep-1'", (str(legacy_saved_path),))
        conn.commit()
    return legacy_folder


def test_migrate_layout_dry_run_does_not_touch_disk(isolated_env, feed_df_factory, mock_download):
    episode = _download_one(feed_df_factory, mock_download)
    legacy_folder = _simulate_old_layout(episode)

    result = services.migrate_layout(apply=False)
    assert result.success
    assert result.moves[0].status == 'planned'
    assert legacy_folder.exists(), "dry run must not move anything"


def test_migrate_layout_apply_moves_file_and_updates_db(isolated_env, feed_df_factory, mock_download):
    episode = _download_one(feed_df_factory, mock_download)
    legacy_folder = _simulate_old_layout(episode)

    result = services.migrate_layout(apply=True)
    assert result.success
    assert result.moves[0].status == 'moved'
    assert not legacy_folder.exists()

    new_episode = services.list_episodes('test_podcast').episodes[0]
    new_path = Path(new_episode.saved_path)
    assert new_path.exists()
    assert new_path.parent.parent.name == '03', "episode folder should be nested back under a month directory"


def test_migrate_layout_is_idempotent(isolated_env, feed_df_factory, mock_download):
    episode = _download_one(feed_df_factory, mock_download)
    _simulate_old_layout(episode)

    services.migrate_layout(apply=True)
    second_run = services.migrate_layout(apply=False)

    assert second_run.moves[0].status == 'skipped'


def test_migrate_layout_moves_episodes_out_of_a_shared_folder(isolated_env, feed_df_factory, mock_download):
    # Both episodes land in one "{podcast_name}/{year}" folder, then the template goes back to per-episode folders
    services.update_settings('{podcast_name}/{year}', config.DEFAULT_FILENAME_TEMPLATE)
    df = feed_df_factory(episodes=[
        {'id': 'ep-1', 'title': 'Episode One', 'published': '2024-03-07'},
        {'id': 'ep-2', 'title': 'Episode Two', 'published': '2024-04-07'},
    ])
    with patch('podvault.services.feeds.collect_data', return_value=df):
        services.add_feed('https://example.com/test_podcast.xml')
    with patch('podvault.download.downloader._download_with_retry', side_effect=mock_download):
        services.download_all('test_podcast', require_confirmation=False)
    services.update_settings(config.DEFAULT_FOLDER_TEMPLATE, config.DEFAULT_FILENAME_TEMPLATE)

    result = services.migrate_layout(apply=True)

    assert [m.status for m in result.moves] == ['moved', 'moved']
    for episode in services.list_episodes('test_podcast').episodes:
        assert Path(episode.saved_path).exists(), f"{episode.episode_id} lost track of its file"


def test_migrate_layout_renames_files_when_only_the_filename_template_changed(isolated_env, feed_df_factory, mock_download):
    # Issue #10: the folder template was applied, a new filename template wasn't
    episode = _download_one(feed_df_factory, mock_download)
    audio = Path(episode.saved_path)
    sidecar = audio.with_suffix('.xml')
    sidecar.write_text('<rss/>')
    assert services.update_settings(config.DEFAULT_FOLDER_TEMPLATE, '{date} - {episode_title}').success  # the reporter's

    dry = services.migrate_layout(apply=False)
    assert [m.status for m in dry.moves] == ['planned'] and '→ 2024-03-07 - Episode One' in dry.moves[0].detail
    assert audio.exists(), "dry run must not rename anything"

    assert [m.status for m in services.migrate_layout(apply=True).moves] == ['moved']
    new_audio = Path(services.list_episodes('test_podcast').episodes[0].saved_path)
    assert new_audio.parent == audio.parent and new_audio.name == '2024-03-07 - Episode One' + audio.suffix
    assert new_audio.exists() and not audio.exists()
    assert new_audio.with_suffix('.xml').read_text() == '<rss/>' and not sidecar.exists()  # files sharing the base follow
    assert [m.status for m in services.migrate_layout(apply=False).moves] == ['skipped']
