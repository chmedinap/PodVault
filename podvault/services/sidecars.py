"""
Find (and fix) episode XML sidecars that describe another episode.

Before the fix for issue #1, the `<base>.xml` saved next to each audio file
was matched to its feed <item> by substring, so episode 65 could get the XML
of 659, and every episode of a feed whose items share one <link> got the
first item's. The check is offline: a sidecar is right when its <guid>
equals the episode's id (for a feed without <guid>, the id is the enclosure
URL, link or title: see collect_data). `apply=True` rewrites each wrong one
with the right <item> from the current feed; one the feed no longer lists
is only reported, never deleted.
"""

import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from podvault import config
from podvault.data.collection import get_episode_xml_from_rss
from podvault.database.connection import get_db_connection
from podvault.database.queries import table_exists, validate_and_quote_table_name
from podvault.download.downloader import write_episode_xml
from podvault.services.podcasts import list_podcast_table_names
from podvault.services.results import SidecarCheckResult, SidecarIssue
from podvault.services.storage import ProgressCallback
from podvault.validation import validate_podcast_name


def sidecar_belongs_to(xml_path: Path, episode_id: str) -> bool:
    """Whether the saved <item> in `xml_path` is the episode `episode_id`. Raises ET.ParseError if unreadable."""
    item = ET.parse(xml_path).getroot().find('.//item')
    if item is None:
        return False

    def text(tag):
        elem = item.find(tag)
        return (elem.text or '').strip() if elem is not None else ''

    if text('guid'):
        return text('guid') == episode_id
    enclosure = item.find('enclosure')
    enclosure_url = (enclosure.get('url') or '').strip() if enclosure is not None else ''
    return episode_id in (enclosure_url, text('link'), text('title'))


def check_sidecars(podcast_name: Optional[str] = None, apply: bool = False,
                   progress_callback: Optional[ProgressCallback] = None, job_control=None) -> SidecarCheckResult:
    """Check every downloaded episode's XML sidecar, for one podcast or all; with `apply`, rewrite the wrong ones."""
    result = SidecarCheckResult(apply=apply)
    if not os.path.exists(config.DB_PATH):
        result.error = "Database not found. Process feeds first."
        return result

    with get_db_connection(config.DB_PATH) as conn:
        if podcast_name:
            is_valid, error = validate_podcast_name(podcast_name)
            if not is_valid:
                result.error = f"Invalid podcast name '{podcast_name}': {error}"
                return result
            if not table_exists(conn, podcast_name):
                result.error = f"Podcast '{podcast_name}' not found in database."
                return result
            names = [podcast_name]
        else:
            names = list_podcast_table_names(conn)

        targets = []  # (podcast, rss url, id, title, link, sidecar path)
        for name in names:
            row = conn.execute("SELECT rss_feed_url FROM summary WHERE name = ?", (name,)).fetchone()
            rss_feed_url = row[0] if row else None
            for episode_id, title, link, saved_path in conn.execute(
                    f"SELECT id, title, link, Saved_Path FROM {validate_and_quote_table_name(name)} "
                    f"WHERE Saved_Path IS NOT NULL AND Saved_Path != ''"):
                xml_path = Path(saved_path).with_suffix('.xml')
                if xml_path.is_file():
                    targets.append((name, rss_feed_url, episode_id, title, link, xml_path))

    for index, (name, rss_feed_url, episode_id, title, link, xml_path) in enumerate(targets, 1):
        if job_control is not None and job_control.is_cancelled():
            break
        if progress_callback:
            progress_callback(index, len(targets), f"checking {xml_path.name}")
        result.checked += 1
        issue = SidecarIssue(podcast_name=name, episode_title=title or episode_id, path=str(xml_path), status='wrong')
        try:
            if sidecar_belongs_to(xml_path, episode_id):
                continue
        except ET.ParseError as e:
            issue.detail = f"unreadable: {e}"
        if apply:
            episode_xml = get_episode_xml_from_rss(rss_feed_url, episode_id, title, link) if rss_feed_url else None
            if episode_xml:
                write_episode_xml(xml_path, episode_xml)
                issue.status = 'fixed'
            else:
                issue.status = 'not_in_feed'
                issue.detail = "the feed no longer lists this episode: delete the file by hand if you don't want it"
        result.issues.append(issue)
    return result


def run_xml_check(progress_callback: Optional[ProgressCallback] = None, job_control=None) -> str:
    """JobRunner target (job_type='xml_check'): the Storage page reads the result back from this job's `message`."""
    result = check_sidecars(progress_callback=progress_callback, job_control=job_control)
    if result.error:
        raise RuntimeError(result.error)
    return f"{len(result.issues)} of {result.checked} belong to another episode"


def run_xml_fix(progress_callback: Optional[ProgressCallback] = None, job_control=None) -> str:
    """JobRunner target (job_type='xml_fix'): rewrite every wrong sidecar from its feed."""
    result = check_sidecars(apply=True, progress_callback=progress_callback, job_control=job_control)
    if result.error:
        raise RuntimeError(result.error)
    left = sum(1 for i in result.issues if i.status == 'not_in_feed')
    fixed = len(result.issues) - left
    return f"{fixed} fixed" + (f", {left} no longer in the feed (run 'podvault check-xml' to list them)" if left else "")
