"""
Notifications (1.5.0): tell the person running PodVault when something
happens while nobody is looking — episodes downloaded, a job failed, a feed
moved, corrupt files found, the disk running low.

Targets come from the environment (both optional, both may be set):
- PODVAULT_NTFY_URL: a ntfy topic URL, e.g. https://ntfy.sh/my-random-topic
  (PODVAULT_NTFY_TOKEN for a protected topic on your own ntfy server). Sent
  as ntfy's JSON message, so titles with any characters work.
- PODVAULT_WEBHOOK_URL: receives a JSON POST {app, event, title, message,
  podcast} for anything else (Home Assistant, n8n, Discord bridges...).

These URLs are set by whoever runs PodVault, so they may point at the local
network (unlike feed URLs). A notification that can't be delivered is only
logged: it never fails the download or sync that triggered it.
"""

import re
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

import requests

from podvault import config
from podvault.logging_config import setup_logging

logger = setup_logging(__name__)

TIMEOUT_SECONDS = 5
_NTFY_PRIORITY = {'low': 2, 'default': 3, 'high': 4}
_NTFY_TAGS = {
    'episodes_downloaded': ['headphones'],
    'job_failed': ['warning'],
    'feed_moved': ['arrow_right'],
    'corrupt_files': ['rotating_light'],
    'low_disk': ['floppy_disk'],
    'test': ['white_check_mark'],
}


_URL = re.compile(r'https?://[^\s/?#\'"]+[^\s\'"]*')


def _redact_urls(text: str) -> str:
    """
    Keep only scheme and host of any URL. Private feeds (Patreon, Supercast...)
    carry their access token in the path or query, and a ntfy.sh topic can be
    read by anyone who knows its name: the host is enough to tell which feed.
    """
    def short(match):
        parts = urlsplit(match.group(0))
        rest = match.group(0)[len(f'{parts.scheme}://{parts.netloc}'):]
        return f'{parts.scheme}://{parts.netloc}' + ('/…' if rest.strip('/') else '')
    return _URL.sub(short, text or '')


def enabled() -> bool:
    return bool(config.NTFY_URL or config.WEBHOOK_URL)


def _send_ntfy(event: str, title: str, message: str, priority: str) -> None:
    # JSON publishing goes to the server root with the topic in the body (headers can't carry UTF-8 titles)
    parts = urlsplit(config.NTFY_URL)
    base_path, _, topic = parts.path.rstrip('/').rpartition('/')
    headers = {'User-Agent': config.USER_AGENT}
    if config.NTFY_TOKEN:
        headers['Authorization'] = f'Bearer {config.NTFY_TOKEN}'
    response = requests.post(
        urlunsplit((parts.scheme, parts.netloc, base_path + '/', '', '')),
        json={'topic': topic, 'title': title, 'message': message,
              'priority': _NTFY_PRIORITY.get(priority, 3), 'tags': _NTFY_TAGS.get(event, [])},
        headers=headers, timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def _send_webhook(event: str, title: str, message: str, podcast: Optional[str]) -> None:
    response = requests.post(
        config.WEBHOOK_URL,
        json={'app': 'PodVault', 'event': event, 'title': title, 'message': message, 'podcast': podcast},
        headers={'User-Agent': config.USER_AGENT}, timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def notify(event: str, title: str, message: str, podcast: Optional[str] = None, priority: str = 'default') -> bool:
    """Send to every configured target. True if all of them accepted it (and at least one is configured)."""
    title, message = _redact_urls(title), _redact_urls(message)
    targets = []
    if config.NTFY_URL:
        targets.append(('ntfy', lambda: _send_ntfy(event, title, message, priority)))
    if config.WEBHOOK_URL:
        targets.append(('webhook', lambda: _send_webhook(event, title, message, podcast)))
    delivered = bool(targets)
    for name, send in targets:
        try:
            send()
        except Exception as e:  # never let a notification break the work that triggered it
            delivered = False
            logger.warning(f"Couldn't send the '{event}' notification via {name}: {e}")
    return delivered


def notify_job_outcome(job_type: str, podcast_name: Optional[str], result, error: Optional[str] = None) -> None:
    """Called by the job runner when a background job ends (not when the user cancels it)."""
    label = f"'{podcast_name}'" if podcast_name else 'PodVault'
    if error is not None:
        notify('job_failed', f'{job_type.replace("_", " ").capitalize()} failed', f'{label}: {error}',
               podcast=podcast_name, priority='high')
        return
    downloaded = getattr(result, 'downloaded', 0) or 0
    if job_type.startswith('download') and downloaded > 0:
        notify('episodes_downloaded', f'{downloaded} new episode(s) downloaded',
               f'{label}: {downloaded} episode(s) ready to listen to.', podcast=podcast_name, priority='low')
