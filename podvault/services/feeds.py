"""
Service layer for feed ingestion (add a feed / process the feeds file).

The feeds file defaults to `config.FEEDS_FILE` (`PODVAULT_FEEDS_FILE`) —
before Fase 24 every caller hardcoded `'feeds.txt'` relative to the
working directory, so in Docker the web UI's "add feed" wrote outside the
`/app/data` volume and the list was lost on every image rebuild.

Extracted from cli.py so the same logic can be triggered from a web
handler or a background job, not just the argparse entry point.
"""

import os
import sqlite3
from pathlib import Path
from typing import Callable, List, Optional

import pandas as pd
import requests

from podvault import config
from podvault.data.collection import collect_data, normalize_feed_url, search_apple_podcasts
from podvault.database.backup import maybe_backup_database, preserve_corrupt_database
from podvault.database.connection import clean_dataframe_for_sqlite, get_db_connection, is_valid_database
from podvault.database.queries import table_exists, validate_and_quote_table_name
from podvault.database.schema import add_download_columns_to_table, add_indexes_to_table, add_podcast_image_url_to_summary
from podvault.download.metadata import update_summary
from podvault.logging_config import setup_logging
from podvault.services.notify import notify
from podvault.services.podcasts import NON_PODCAST_TABLES
from podvault.services.results import FeedResult, PodcastSearchHit, PodcastSearchResult, ProcessFeedsResult
from podvault.validation import (
    sanitize_podcast_name,
    validate_feed_url,
    validate_file_path,
    validate_podcast_name,
)

logger = setup_logging(__name__)

ProgressCallback = Callable[[int, int, str], None]

# Columns that only ever hold local app state (never RSS data): re-processing a
# feed must not stomp on these for episodes we already know about.
_TRACKING_COLUMNS = [
    'status', 'Saved_Path', 'Size', 'File_name', 'custom_title',
    'Checksum', 'checksum_verified_at', 'checksum_status',
]


def _known_episode_ids(conn, table_name: str) -> set:
    """Episode ids the podcast already has (none for a podcast's first sync)."""
    if not table_exists(conn, table_name):
        return set()
    safe_table_name = validate_and_quote_table_name(table_name)
    return {row[0] for row in conn.execute(f"SELECT id FROM {safe_table_name}")}


def _preserve_download_state(conn, table_name: str, df: pd.DataFrame) -> pd.DataFrame:
    """
    Carry download-tracking state over from the existing table into a
    freshly-parsed feed DataFrame, matched by episode id.

    `collect_data()` always returns a brand-new DataFrame where every
    episode is 'not downloaded' with no saved path — that's correct for a
    podcast's first sync, but re-processing a feed you've already
    downloaded episodes from used to write this fresh DataFrame straight
    over the table (`to_sql(if_exists='replace')`), silently wiping every
    episode's download status, saved file path, and custom title. This
    restores that state for any episode id that already existed before
    the write happens, so re-syncing a feed only adds new episodes.
    """
    if not table_exists(conn, table_name):
        return df

    safe_table_name = validate_and_quote_table_name(table_name)
    cursor = conn.cursor()
    cursor.execute(f"PRAGMA table_info({safe_table_name})")
    existing_columns = {row[1] for row in cursor.fetchall()}

    columns_to_restore = [col for col in _TRACKING_COLUMNS if col in existing_columns]
    if not columns_to_restore:
        return df

    select_columns = ', '.join(f'"{col}"' for col in ['id'] + columns_to_restore)
    existing = pd.read_sql_query(f"SELECT {select_columns} FROM {safe_table_name}", conn)
    if existing.empty:
        return df

    merged = df.merge(existing, on='id', how='left', suffixes=('', '_existing'))
    for col in columns_to_restore:
        existing_col = f'{col}_existing'
        if existing_col in merged.columns:
            # Prefer the value already on record; episodes new to this sync have
            # no match in `existing`, so they fall back to df's fresh default.
            merged[col] = merged[existing_col].combine_first(merged[col])
            merged = merged.drop(columns=[existing_col])
    return merged


def _combine_with_removed_episodes(conn, table_name: str, df: pd.DataFrame) -> pd.DataFrame:
    """
    Mark every episode in `df` as `in_feed=1` (it's in this fetch), and union
    in — verbatim, with `in_feed=0` — any episode already stored under
    `table_name` that this fetch's feed no longer lists.

    `process_single_feed` writes with `to_sql(if_exists='replace')`: without
    this, an episode a podcast delists (or a feed that shrinks to only its
    last N items) would simply vanish from the table on the next sync,
    exactly the kind of loss a vault exists to prevent. Once marked
    `in_feed=0` a row is never touched again by a future sync unless the
    episode's id reappears in a live fetch, at which point it naturally goes
    back to `in_feed=1` and picks up any RSS-derived field changes as usual.
    """
    df = df.copy()
    df['in_feed'] = 1

    if not table_exists(conn, table_name):
        return df

    # Ensure the old table has `in_feed` (and friends) before reading it back —
    # relevant the first time this runs against a table created before this
    # column existed; existing rows default to 1 (assumed present) via the
    # column's DEFAULT, which is safe since it's about to be overridden to 0
    # for whichever ones this fetch shows are actually gone.
    add_download_columns_to_table(conn, table_name)

    safe_table_name = validate_and_quote_table_name(table_name)
    existing_ids = pd.read_sql_query(f"SELECT id FROM {safe_table_name}", conn)['id']
    removed_ids = set(existing_ids) - set(df['id'])
    if not removed_ids:
        return df

    placeholders = ', '.join('?' for _ in removed_ids)
    removed_df = pd.read_sql_query(
        f"SELECT * FROM {safe_table_name} WHERE id IN ({placeholders})", conn, params=list(removed_ids),
    )
    removed_df['in_feed'] = 0
    return pd.concat([df, removed_df], ignore_index=True, sort=False)


def _table_name_for_feed(conn, title: str, rss_feed_url: str) -> str:
    """
    The table a feed's episodes live in. A feed already in the library keeps
    its table even if it changes its title (otherwise its history, schedule
    and downloads would split off into a new, empty podcast). A new feed gets
    its normalized title, unless that is an internal table or belongs to a
    different feed, in which case a suffix keeps the two apart.
    """
    try:
        # Oldest row first: a feed split into two podcasts before 1.3.2 keeps syncing into the original one
        row = conn.execute(
            "SELECT name FROM summary WHERE rss_feed_url = ? ORDER BY rowid LIMIT 1", (rss_feed_url,)
        ).fetchone()
    except sqlite3.Error:  # no summary table (or no rss_feed_url column) yet: nothing to match
        row = None
    if row:
        return row[0]

    base = f"{title}_podcast" if title in NON_PODCAST_TABLES else title
    name, suffix = base, 2
    while _owned_by_other_feed(conn, name, rss_feed_url):
        name, suffix = f"{base}_{suffix}", suffix + 1
    return name


def _owned_by_other_feed(conn, name: str, rss_feed_url: str) -> bool:
    try:
        row = conn.execute("SELECT rss_feed_url FROM summary WHERE name = ?", (name,)).fetchone()
    except sqlite3.Error:
        return False
    # A row without a URL predates that column: assume it's this same feed, as before
    return bool(row and row[0] and row[0] != rss_feed_url)


def _empty_feed_error(df: pd.DataFrame, suffix: str = '') -> str:
    """Why `collect_data` came back empty: the feed couldn't be read (with the reason), or it really has no episodes."""
    reason = df.attrs.get('fetch_error')
    return f"Couldn't read the feed: {reason}{suffix}" if reason else f"No episodes found in feed{suffix}"


def _follow_moved_feed(conn, result: FeedResult, podcast_name: str, old_url: str, new_url: str) -> FeedResult:
    """
    The feed announced a new address (<itunes:new-feed-url>): switch the
    podcast to it and sync from there, keeping its history, schedule and
    downloads. Anything doubtful leaves the podcast on the old URL (already
    synced in `result`) and only logs why. One hop per sync.
    """
    is_valid, error = validate_feed_url(new_url)  # also refuses private/local addresses
    if not is_valid:
        logger.warning(f"'{podcast_name}' says it moved to {new_url!r}, not following: {error}")
        return result
    owner = conn.execute(
        "SELECT name FROM summary WHERE rss_feed_url = ? AND name != ?", (new_url, podcast_name)).fetchone()
    if owner:
        logger.warning(f"'{podcast_name}' says it moved to {new_url}, which already belongs to '{owner[0]}'; not following")
        return result
    new_df = collect_data(new_url)  # the sync below reuses this download through the RSS cache
    if new_df.empty:
        logger.warning(f"'{podcast_name}' says it moved to {new_url}, not following: {_empty_feed_error(new_df)}")
        return result
    if new_df.attrs.get('new_feed_url') == old_url:
        logger.warning(f"'{podcast_name}': {old_url} and {new_url} point at each other; staying on {old_url}")
        return result

    conn.execute("UPDATE summary SET rss_feed_url = ? WHERE name = ?", (new_url, podcast_name))
    conn.commit()
    _replace_in_feeds_file(old_url, new_url)
    moved = process_single_feed(conn, new_url, follow_moves=False)
    if moved.success:
        moved.moved_from = old_url
        moved.new_episodes += result.new_episodes  # the ones the old address brought in this same sync
        logger.info(f"'{podcast_name}' moved from {old_url} to {new_url}; following it")
        notify('feed_moved', 'A podcast moved to a new feed', f"'{podcast_name}' now syncs from {new_url}.",
               podcast=podcast_name)
    return moved


def process_single_feed(conn, feed_url: str, follow_moves: bool = True) -> FeedResult:
    is_valid, error = validate_feed_url(feed_url)
    if not is_valid:
        return FeedResult(feed_url=feed_url, success=False, skipped=True, error=error)

    try:
        normalized_url = normalize_feed_url(feed_url)
        df = collect_data(normalized_url)

        if df.empty:
            return FeedResult(feed_url=feed_url, success=False, error=_empty_feed_error(df))

        title = df['author'].iloc[0]
        is_valid, error = validate_podcast_name(title)
        if not is_valid:
            title = sanitize_podcast_name(title)

        rss_feed_url = df.attrs.get('rss_feed_url') if hasattr(df, 'attrs') else None
        podcast_image_url = df.attrs.get('podcast_image_url') if hasattr(df, 'attrs') else None
        new_url = df.attrs.get('new_feed_url')  # read now: the merge in _preserve_download_state drops attrs
        if not rss_feed_url:
            rss_feed_url = normalized_url
        title = _table_name_for_feed(conn, title, rss_feed_url)

        episodes_found = len(df)
        new_episodes = len(set(df['id']) - _known_episode_ids(conn, title))
        df = _preserve_download_state(conn, title, df)
        df = _combine_with_removed_episodes(conn, title, df)
        df_clean = clean_dataframe_for_sqlite(df)
        df_clean.to_sql(title, conn, if_exists='replace', index=False)
        add_indexes_to_table(conn, title)
        update_summary(conn, title, podcast_image_url=podcast_image_url, rss_feed_url=rss_feed_url)

        result = FeedResult(feed_url=feed_url, success=True, podcast_name=title,
                            episodes_found=episodes_found, new_episodes=new_episodes)
        if follow_moves and new_url and new_url != rss_feed_url:
            try:
                return _follow_moved_feed(conn, result, title, rss_feed_url, new_url)
            except Exception as e:  # the sync itself succeeded; a failed move must not hide that
                logger.error(f"Couldn't follow '{title}' to {new_url}: {e}")
        return result

    except Exception as e:
        logger.error(f"Error processing feed '{feed_url}': {e}")
        return FeedResult(feed_url=feed_url, success=False, error=str(e))


def find_podcasts(term: str) -> PodcastSearchResult:
    """
    Search Apple Podcasts' directory by name, so a podcast can be added without
    knowing its feed URL. Only results with a feed URL PodVault would accept are
    returned; adding one still goes through the normal add_feed checks.
    """
    term = (term or '').strip()
    result = PodcastSearchResult(term=term)
    if len(term) < 2:
        return result
    try:
        raw = search_apple_podcasts(term)
    except (requests.RequestException, ValueError) as e:
        logger.warning(f"Apple podcast search for {term!r} failed: {e}")
        result.error = "Couldn't reach Apple's podcast search. Try again later, or paste the feed URL instead."
        return result
    for item in raw:
        feed_url = (item.get('feedUrl') or '').strip()
        if not feed_url or not validate_feed_url(feed_url)[0]:
            continue
        artwork = item.get('artworkUrl100') or item.get('artworkUrl60') or ''
        result.hits.append(PodcastSearchHit(
            title=item.get('collectionName') or item.get('trackName') or feed_url,
            author=item.get('artistName') or '',
            feed_url=feed_url,
            artwork_url=artwork if artwork.startswith('https://') else None,
        ))
    return result


def read_feeds_file(feeds_file: Optional[str] = None) -> List[str]:
    """Feed URLs listed in `feeds_file` (default `config.FEEDS_FILE`), skipping blanks and `#` comments."""
    feeds_path = Path(feeds_file or config.FEEDS_FILE)
    if not feeds_path.exists():
        return []
    with open(feeds_path, 'r', encoding='utf-8') as f:
        lines = [line.strip() for line in f.readlines()]
    return [line for line in lines if line and not line.startswith('#')]


def append_to_feeds_file(feed_urls: List[str], feeds_file: Optional[str] = None) -> List[str]:
    """Append whichever of `feed_urls` aren't already listed; returns the ones actually added."""
    feeds_path = Path(feeds_file or config.FEEDS_FILE)
    existing = set(read_feeds_file(str(feeds_path)))
    new_urls = []
    for url in feed_urls:
        if url not in existing and url not in new_urls:
            new_urls.append(url)
    if not new_urls:
        return []
    feeds_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = '\n' if feeds_path.exists() and feeds_path.stat().st_size > 0 else ''
    with open(feeds_path, 'a', encoding='utf-8') as f:
        f.write(prefix + ''.join(f"{url}\n" for url in new_urls))
    return new_urls


def _replace_in_feeds_file(old_url: str, new_url: str, feeds_file: Optional[str] = None) -> None:
    """Swap every feeds.txt line that resolves to `old_url` (also an Apple link to it) for `new_url`, keeping comments."""
    feeds_path = Path(feeds_file or config.FEEDS_FILE)
    lines = feeds_path.read_text(encoding='utf-8').splitlines() if feeds_path.exists() else []
    kept = []
    for line in lines:
        url = line.strip()
        if url and not url.startswith('#'):
            try:
                resolved = normalize_feed_url(url)
            except Exception:  # can't resolve (e.g. offline Apple lookup): keep the line as is
                resolved = url
            if old_url in (url, resolved):
                continue
        kept.append(line)
    if new_url not in (line.strip() for line in kept):
        kept.append(new_url)
    feeds_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = feeds_path.with_name(feeds_path.name + '.tmp')
    tmp_path.write_text('\n'.join(kept) + '\n', encoding='utf-8')
    os.replace(tmp_path, feeds_path)


def repoint_feed(
    podcast_name: str, new_feed_url: str, feeds_file: Optional[str] = None,
    progress_callback: Optional[ProgressCallback] = None, job_control=None,
) -> ProcessFeedsResult:
    """
    Point an existing podcast at a new feed URL (the publisher moved it), so
    its next syncs land in the same podcast instead of a new "<title>_2" one.
    Replaces the old URL in feeds.txt, then syncs the new feed once.
    """
    is_valid, error = validate_podcast_name(podcast_name)
    if not is_valid:
        return ProcessFeedsResult(error=f"Invalid podcast name '{podcast_name}': {error}")
    is_valid, error = validate_feed_url(new_feed_url)
    if not is_valid:
        return ProcessFeedsResult(error=f"Invalid feed URL: {error}")
    if not os.path.exists(config.DB_PATH):
        return ProcessFeedsResult(error="Database not found. Process feeds first.")

    try:
        normalized_url = normalize_feed_url(new_feed_url)
    except Exception as e:
        return ProcessFeedsResult(error=f"Couldn't resolve that feed URL: {e}")

    with get_db_connection(config.DB_PATH) as conn:
        try:
            row = conn.execute("SELECT rss_feed_url FROM summary WHERE name = ?", (podcast_name,)).fetchone()
            other = conn.execute(
                "SELECT name FROM summary WHERE rss_feed_url = ? AND name != ?", (normalized_url, podcast_name),
            ).fetchone()
        except sqlite3.Error:
            row = other = None
        if row is None:
            return ProcessFeedsResult(error=f"Podcast '{podcast_name}' not found in database.")
        if other:
            return ProcessFeedsResult(error=f"That feed already belongs to podcast '{other[0]}'.")
        old_url = row[0]

        # Fetch the new feed before changing anything: a typo or a dead URL must leave the old one in place.
        # The sync below reuses this download through the RSS cache.
        try:
            new_df = collect_data(normalized_url)
        except Exception as e:
            return ProcessFeedsResult(error=f"Couldn't read the feed: {e}; nothing was changed.")
        if new_df.empty:
            return ProcessFeedsResult(error=_empty_feed_error(new_df, "; nothing was changed."))

        conn.execute("UPDATE summary SET rss_feed_url = ? WHERE name = ?", (normalized_url, podcast_name))
        conn.commit()

    if old_url and old_url != normalized_url:
        _replace_in_feeds_file(old_url, new_feed_url, feeds_file)
    else:
        append_to_feeds_file([new_feed_url], feeds_file)
    return process_feed_urls([new_feed_url], progress_callback=progress_callback)


def process_feed_urls(feed_urls: List[str], progress_callback: Optional[ProgressCallback] = None) -> ProcessFeedsResult:
    """Sync each of `feed_urls` into the database, one at a time (backing the database up first)."""
    db_path = config.DB_PATH
    if os.path.exists(db_path) and not is_valid_database(db_path):
        logger.warning(f"Database {db_path} is corrupted. Recreating it.")
        preserve_corrupt_database(db_path)
        os.remove(db_path)
    else:
        # Each sync rewrites podcast tables wholesale; keep a recent copy first.
        maybe_backup_database(db_path)

    total = len(feed_urls)
    results = []
    with get_db_connection(db_path) as conn:
        add_podcast_image_url_to_summary(conn)

        for idx, feed_url in enumerate(feed_urls, 1):
            if progress_callback:
                try:
                    progress_callback(idx, total, feed_url)
                except Exception:
                    logger.debug("progress_callback raised an exception", exc_info=True)
            results.append(process_single_feed(conn, feed_url))

    return ProcessFeedsResult(feeds=results)


def process_feeds_file(feeds_file: Optional[str] = None, progress_callback: Optional[ProgressCallback] = None) -> ProcessFeedsResult:
    """Process every feed URL listed in `feeds_file` (default `config.FEEDS_FILE`), one at a time."""
    feeds_file = feeds_file or config.FEEDS_FILE
    is_valid, error = validate_file_path(feeds_file)
    if not is_valid:
        return ProcessFeedsResult(error=f"Invalid file path '{feeds_file}': {error}")

    feeds_path = Path(feeds_file)
    if not feeds_path.exists():
        return ProcessFeedsResult(error=f"{feeds_file} not found")

    feed_urls = read_feeds_file(feeds_file)
    if not feed_urls:
        return ProcessFeedsResult(error=f"No feeds found in {feeds_file}")

    return process_feed_urls(feed_urls, progress_callback=progress_callback)


def add_feed(
    feed_url: str,
    feeds_file: Optional[str] = None,
    progress_callback: Optional[ProgressCallback] = None,
    job_control=None,
) -> ProcessFeedsResult:
    """Append `feed_url` to `feeds_file` (creating it if needed) and process it.

    `job_control` isn't used here — parsing one feed is fast enough that
    cancelling mid-flight isn't worth the complexity — but every JobRunner
    target accepts it for a consistent calling convention (see jobs.py).
    """
    is_valid, error = validate_feed_url(feed_url)
    if not is_valid:
        return ProcessFeedsResult(error=f"Invalid feed URL: {error}")

    feeds_file = feeds_file or config.FEEDS_FILE
    append_to_feeds_file([feed_url], feeds_file)

    # Only the new feed: the result (and the job's success) must reflect this feed, not the
    # rest of feeds.txt, and re-syncing the whole library on every add was wasted work.
    return process_feed_urls([feed_url], progress_callback=progress_callback)
