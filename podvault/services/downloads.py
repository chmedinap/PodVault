"""
Service layer for downloading episodes.

Extracted from cli.py so the same logic can be triggered from a web
handler or background job. `download_all` exposes `require_confirmation`
because `download_all_episodes` normally blocks on an interactive `input()`
prompt, which would hang forever if called from a non-interactive context
(a background job has no stdin to read from).
"""

import os
import time
from typing import Callable, List, Optional

from podvault import config
from podvault.database.connection import get_db_connection
from podvault.database.queries import table_exists
from podvault.download.downloader import download_all_episodes, download_last_episode, download_one_episode
from podvault.services.episodes import list_episodes
from podvault.services.results import DownloadResult, EpisodeInfo
from podvault.services.storage import low_disk, low_disk_message
from podvault.validation import validate_podcast_name

ProgressCallback = Callable[[int, int, str], None]


def download_all(
    podcast_name: str,
    require_confirmation: bool = True,
    progress_callback: Optional[ProgressCallback] = None,
    job_control=None,
) -> DownloadResult:
    """Download every not-yet-downloaded episode of `podcast_name`.

    Set `require_confirmation=False` when calling from a background job or
    web request — there's no terminal to answer the "yes/no" prompt.

    `job_control` (Fase 22), if given, lets a separate request cancel this
    job, pause it, or skip a specific episode — all checked between
    episodes, never mid-download (see `JobControl`'s docstring).
    """
    is_valid, error = validate_podcast_name(podcast_name)
    if not is_valid:
        return DownloadResult(success=False, error=f"Invalid podcast name '{podcast_name}': {error}")

    db_path = config.DB_PATH
    if not os.path.exists(db_path):
        return DownloadResult(success=False, error="Database not found. Process feeds first.")

    free = low_disk()
    if free is not None:
        return DownloadResult(success=False, error=low_disk_message(free))

    with get_db_connection(db_path) as conn:
        if not table_exists(conn, podcast_name):
            return DownloadResult(success=False, error=f"Podcast '{podcast_name}' not found in database.")

        successful, total = download_all_episodes(
            conn,
            podcast_name,
            require_confirmation=require_confirmation,
            progress_callback=progress_callback,
            job_control=job_control,
        )
        # total == 0: nothing was pending, which is a finished job, not a failed one
        return DownloadResult(success=successful > 0 or total == 0, downloaded=successful, total=total)


def download_last(
    podcast_name: str, progress_callback: Optional[ProgressCallback] = None, job_control=None,
) -> DownloadResult:
    """Download only the most recent not-yet-downloaded episode of `podcast_name`."""
    is_valid, error = validate_podcast_name(podcast_name)
    if not is_valid:
        return DownloadResult(success=False, error=f"Invalid podcast name '{podcast_name}': {error}")

    db_path = config.DB_PATH
    if not os.path.exists(db_path):
        return DownloadResult(success=False, error="Database not found. Process feeds first.")

    free = low_disk()
    if free is not None:
        return DownloadResult(success=False, error=low_disk_message(free))

    if job_control is not None and job_control.is_cancelled():
        return DownloadResult(success=False, error="Cancelled before it started.")

    with get_db_connection(db_path) as conn:
        if not table_exists(conn, podcast_name):
            return DownloadResult(success=False, error=f"Podcast '{podcast_name}' not found in database.")

        if not preview_pending(podcast_name):
            return DownloadResult(success=True, downloaded=0, total=0)  # nothing pending: done, not failed

        if progress_callback:
            progress_callback(0, 1, f"Downloading last episode for '{podcast_name}'")
        success = download_last_episode(conn, podcast_name)
        if progress_callback:
            progress_callback(1, 1, "Done" if success else "Failed")

        return DownloadResult(success=success, downloaded=1 if success else 0, total=1)


def download_episode(
    podcast_name: str, episode_id: str, progress_callback: Optional[ProgressCallback] = None, job_control=None,
) -> DownloadResult:
    """
    Download (or re-download) exactly one episode — the true single-episode
    fetch Fase 22 adds, as opposed to `download_all`, which processes every
    pending/missing episode of a podcast.
    """
    is_valid, error = validate_podcast_name(podcast_name)
    if not is_valid:
        return DownloadResult(success=False, error=f"Invalid podcast name '{podcast_name}': {error}")

    db_path = config.DB_PATH
    if not os.path.exists(db_path):
        return DownloadResult(success=False, error="Database not found. Process feeds first.")

    free = low_disk()
    if free is not None:
        return DownloadResult(success=False, error=low_disk_message(free))

    if job_control is not None and job_control.is_cancelled():
        return DownloadResult(success=False, error="Cancelled before it started.")

    with get_db_connection(db_path) as conn:
        if not table_exists(conn, podcast_name):
            return DownloadResult(success=False, error=f"Podcast '{podcast_name}' not found in database.")

        if progress_callback:
            progress_callback(0, 1, f"Downloading episode {episode_id} of '{podcast_name}'")
        # Always a fresh fetch: this is the "Re-download" action, so an existing (maybe corrupt) file is replaced
        success = download_one_episode(conn, podcast_name, episode_id, force=True)
        if progress_callback:
            progress_callback(1, 1, "Done" if success else "Failed")

        return DownloadResult(success=success, downloaded=1 if success else 0, total=1)


def redownload_episodes(
    podcast_name: str, episode_ids: List[str], progress_callback: Optional[ProgressCallback] = None, job_control=None,
) -> DownloadResult:
    """Force a fresh fetch of each of `episode_ids`, e.g. every corrupt file of one podcast."""
    return download_episodes(podcast_name, episode_ids, progress_callback, job_control, verb='Re-downloading')


def download_episodes(
    podcast_name: str, episode_ids: List[str], progress_callback: Optional[ProgressCallback] = None, job_control=None,
    verb: str = 'Downloading',
) -> DownloadResult:
    """
    Download exactly `episode_ids` of one podcast (auto-download's new episodes,
    or `redownload_episodes`' corrupt ones), waiting `config.DEFAULT_DELAY_SECONDS`
    between them like `download_all` does, so a batch doesn't hammer the
    publisher's server.
    """
    total = len(episode_ids)
    downloaded = 0
    for idx, episode_id in enumerate(episode_ids):
        if job_control is not None and job_control.is_cancelled():
            break
        if idx and config.DEFAULT_DELAY_SECONDS:
            time.sleep(config.DEFAULT_DELAY_SECONDS)
        if progress_callback:
            progress_callback(idx, total, f"{verb} episode {idx + 1} of {total} of '{podcast_name}'")
        result = download_episode(podcast_name, episode_id)
        if result.error:  # podcast-level problem (bad name, no DB, missing table): the rest would fail too
            return DownloadResult(success=False, downloaded=downloaded, total=total, error=result.error)
        downloaded += result.downloaded
    if progress_callback:
        progress_callback(total, total, "Done")
    return DownloadResult(success=downloaded == total, downloaded=downloaded, total=total)


def preview_pending(podcast_name: str) -> List[EpisodeInfo]:
    """
    Preview, for the Queue page, which episodes `download_all` would pick up
    right now — same rows, same newest-first order as
    `download_all_episodes`'s own query (status not-downloaded or missing),
    just filtered client-side from `list_episodes()` instead of a second SQL
    query. Display-only: may go slightly stale if state changes between this
    call and an actual download run, which is fine for a queue preview.
    """
    result = list_episodes(podcast_name)
    if result.error:
        return []
    return [e for e in result.episodes if e.status in (config.EPISODE_STATUS_NOT_DOWNLOADED, config.EPISODE_STATUS_MISSING)]
