"""
Transcripts and chapters an episode offers through the Podcasting 2.0 tags
(<podcast:transcript>, <podcast:chapters>), read from the episode's <item>
XML (the same snippet saved as `<base>.xml`). feedparser keeps only the last
transcript of an item, so the XML is read directly to archive every variant.

Each file is saved next to the audio with the episode's base name, so the
layout migration moves it along: `<base>.transcript[.<language>].<ext>` and
`<base>.chapters.json`.
"""

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import List, Optional, Tuple
from urllib.parse import urlparse

PODCAST_NS = '{https://podcastindex.org/namespace/1.0}'
_TRANSCRIPT_EXTENSIONS = {
    'text/vtt': 'vtt', 'application/x-subrip': 'srt', 'application/srt': 'srt', 'text/srt': 'srt',
    'application/json': 'json', 'text/html': 'html', 'text/plain': 'txt',
}
_SAFE_EXTENSION = re.compile(r'^[a-z0-9]{1,5}$')
_SAFE_LANGUAGE = re.compile(r'^[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*$')


def _extension(media_type: str, url: str) -> str:
    ext = _TRANSCRIPT_EXTENSIONS.get(media_type.split(';')[0].strip().lower())
    if not ext:
        ext = PurePosixPath(urlparse(url).path).suffix.lstrip('.').lower()
    return ext if _SAFE_EXTENSION.match(ext or '') else 'txt'  # feed values never shape a path beyond this


def episode_extras(item_xml: str) -> List[Tuple[str, str]]:
    """(url, filename suffix) for every transcript and the chapters file of one episode's <item> XML."""
    try:
        item = ET.fromstring(item_xml)
    except ET.ParseError:
        return []
    extras, used = [], set()
    for transcript in item.iter(PODCAST_NS + 'transcript'):
        url = (transcript.get('url') or '').strip()
        if not url:
            continue
        language = (transcript.get('language') or '').strip()
        language = f".{language.lower()}" if _SAFE_LANGUAGE.match(language) else ''
        suffix = f".transcript{language}.{_extension(transcript.get('type') or '', url)}"
        if suffix not in used:  # the same format and language twice: keep the first
            used.add(suffix)
            extras.append((url, suffix))
    chapters = item.find(PODCAST_NS + 'chapters')
    if chapters is not None and (chapters.get('url') or '').strip():
        extras.append((chapters.get('url').strip(), '.chapters.json'))
    return extras


# What episode_extras() can produce, and nothing else: the only file names the web layer serves
SAVED_SUFFIX = re.compile(r'^\.(?:transcript(?:\.([a-z]{2,3}(?:-[a-z0-9]{1,8})*))?\.([a-z0-9]{1,5})|chapters\.json)$')
MEDIA_TYPES = {'vtt': 'text/vtt', 'srt': 'application/x-subrip', 'json': 'application/json',
               'html': 'text/html', 'txt': 'text/plain'}


@dataclass
class SavedExtra:
    suffix: str                 # e.g. ".transcript.es.srt" or ".chapters.json"
    path: Path
    kind: str                   # "transcript" or "chapters"
    media_type: str
    language: Optional[str] = None


def saved_extra(audio_path: Path, suffix: str) -> Optional[SavedExtra]:
    """The transcript/chapters file `suffix` names next to `audio_path`, if the suffix is valid and the file exists."""
    match = SAVED_SUFFIX.match(suffix or '')
    if not match:
        return None
    path = audio_path.with_name(audio_path.stem + suffix)
    if not path.is_file():
        return None
    if suffix == '.chapters.json':
        return SavedExtra(suffix, path, 'chapters', 'application/json+chapters')
    language, ext = match.groups()
    return SavedExtra(suffix, path, 'transcript', MEDIA_TYPES.get(ext, 'text/plain'), language)


def saved_extras(audio_path: Path) -> List[SavedExtra]:
    """Every transcript and chapters file saved next to an episode's audio (no glob: titles may contain [ ])."""
    prefix = audio_path.stem
    try:
        names = sorted(f.name for f in audio_path.parent.iterdir() if f.name.startswith(prefix + '.'))
    except OSError:
        return []
    extras = (saved_extra(audio_path, name[len(prefix):]) for name in names)
    return [e for e in extras if e]
