"""
Configuration constants for the PodVault application.

Deployment-relevant settings (paths, log level) can be overridden via
environment variables — this is what lets Docker map volumes onto
whatever paths a deployment wants without editing this file. Unset
env vars keep exactly the defaults this file has always had.
"""

import os


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value is not None else default


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    return float(value) if value is not None else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() not in ('0', 'false', 'no', 'off', '')


# Database Configuration
DB_PATH = _env_str('PODVAULT_DB_PATH', 'podvault_data.db')
DB_TIMEOUT = _env_float('PODVAULT_DB_TIMEOUT', 30.0)

# Database Backup Configuration (Fase 23 — see database/backup.py)
BACKUP_ENABLED = _env_bool('PODVAULT_BACKUP_ENABLED', True)
BACKUP_DIR = os.environ.get('PODVAULT_BACKUP_DIR')  # None = a "backups/" folder next to the database
BACKUP_KEEP = _env_int('PODVAULT_BACKUP_KEEP', 7)  # how many automatic backups to keep
BACKUP_INTERVAL_HOURS = _env_float('PODVAULT_BACKUP_INTERVAL_HOURS', 24)  # min time between automatic backups

# Web Interface Authentication (Fase 23 — see web/auth.py)
# HTTP Basic auth is enabled when both are set; leave both unset to disable.
WEB_USERNAME = os.environ.get('PODVAULT_USERNAME')
WEB_PASSWORD = os.environ.get('PODVAULT_PASSWORD')

# Feed URLs pointing at loopback/private/link-local addresses are refused (SSRF: a
# form submit must not make PodVault probe your network). Turn on for a feed on your NAS.
ALLOW_PRIVATE_FEEDS = _env_bool('PODVAULT_ALLOW_PRIVATE_FEEDS', False)

# Sent with every outbound request (feeds, audio, covers, Apple, notifications). Some hosts
# block python-requests' default; PODVAULT_USER_AGENT replaces it for one that blocks this too.
from podvault import __version__  # noqa: E402 (defined before podvault/__init__ imports config)
USER_AGENT = _env_str('PODVAULT_USER_AGENT', '').strip() or f'PodVault/{__version__} (+https://podvault.dev)'

# Public read-only demo (demo.podvault.dev): refuses every change, never starts the scheduler,
# never contacts another server. Not for a real install, so it's not in the public docs.
DEMO = _env_bool('PODVAULT_DEMO', False)

# Notifications (see services/notify.py): a ntfy topic URL and/or a JSON webhook. Both optional.
NTFY_URL = os.environ.get('PODVAULT_NTFY_URL')
# Below this much free space on the downloads disk, PodVault warns and doesn't start new downloads (0 = off)
MIN_FREE_GB = _env_float('PODVAULT_MIN_FREE_GB', 5)
NTFY_TOKEN = os.environ.get('PODVAULT_NTFY_TOKEN')  # access token for a protected topic on your own ntfy
WEBHOOK_URL = os.environ.get('PODVAULT_WEBHOOK_URL')

# PodVault's own podcast feeds (Fase 24 — see services/local_feed.py)
# Public address podcast apps should use, e.g. "https://podvault.example.com"
# (needed behind a reverse proxy; unset = derived from each request).
BASE_URL = os.environ.get('PODVAULT_BASE_URL')

# Extra host names the web interface answers to (comma-separated), e.g. "podvault.example.com"
# behind a reverse proxy. IP addresses, localhost, single-word names and .local/.lan/.home.arpa/
# .internal names always work; "*" turns the check off. See web/security.py (DNS rebinding).
ALLOWED_HOSTS = [h.strip().lower().rstrip('.') for h in os.environ.get('PODVAULT_ALLOWED_HOSTS', '').split(',') if h.strip()]
# Access token for feed URLs when the login is on (apps can't do the browser
# login). Unset = derived from PODVAULT_PASSWORD, so changing the password
# also revokes every feed URL handed out before.
FEED_TOKEN = os.environ.get('PODVAULT_FEED_TOKEN')

# Download Configuration
DOWNLOADS_FOLDER = _env_str('PODVAULT_DOWNLOADS_FOLDER', 'downloads')
DEFAULT_DELAY_SECONDS = _env_int('PODVAULT_DEFAULT_DELAY_SECONDS', 5)
DOWNLOAD_TIMEOUT = _env_int('PODVAULT_DOWNLOAD_TIMEOUT', 30)
CHUNK_SIZE = 8192
BATCH_COMMIT_SIZE = 1  # Episodes per commit: 1, so the Library counts each one as soon as it's downloaded

# Scheduler Configuration (per-podcast auto-refresh, only active under `podvault serve`)
SCHEDULER_POLL_INTERVAL_SECONDS = _env_int('PODVAULT_SCHEDULER_POLL_INTERVAL_SECONDS', 300)

# Retry Configuration
MAX_RETRIES = 3  # Attempts per download, first try included (so 2 retries)
RETRY_DELAY_BASE = 1  # Base delay in seconds for exponential backoff
RETRY_DELAY_MAX = 60  # Maximum delay in seconds for exponential backoff

# Logging Configuration
LOG_LEVEL = _env_str('PODVAULT_LOG_LEVEL', 'INFO')  # DEBUG, INFO, WARNING, ERROR, CRITICAL
LOG_FILE = os.environ.get('PODVAULT_LOG_FILE')  # Set to a file path to enable file logging, None for console only

# RSS Feed Cache Configuration
RSS_CACHE_TTL_HOURS = 1  # Time-to-live for cached RSS feeds in hours
RSS_CACHE_MAX_ENTRIES = 50  # Maximum number of RSS feeds to cache
RSS_CACHE_MAX_SIZE_MB = 100  # Maximum total cache size in megabytes

# File Configuration
MAX_FILENAME_LENGTH = 200
FEEDS_FILE = _env_str('PODVAULT_FEEDS_FILE', 'feeds.txt')

# Episode Status Constants
EPISODE_STATUS_NOT_DOWNLOADED = 'not downloaded'
EPISODE_STATUS_DOWNLOADED = 'downloaded'
EPISODE_STATUS_MISSING = 'missing'  # was downloaded, but the file is gone from disk

# Database Table Names
SUMMARY_TABLE_NAME = 'summary'
APP_SETTINGS_TABLE_NAME = 'app_settings'

# Naming Template Defaults (user-configurable via services.settings / the web Settings screen)
# Available variables: podcast_name, episode_title, episode_number, season_number,
# year, month, day, date, episode_label (episode_number zero-padded, or date if absent)
DEFAULT_FOLDER_TEMPLATE = '{podcast_name}/{year}/{month}/{episode_label} - {episode_title}'
DEFAULT_FILENAME_TEMPLATE = '{episode_title} - {podcast_name}'

# Plotting Configuration
PLOTTING_STYLE = 'seaborn-v0_8'
SEABORN_PALETTE = "husl"
