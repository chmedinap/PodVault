# PodVault

**Self-hosted podcast archiver.** PodVault downloads podcast episodes from RSS feeds or Apple Podcasts links, organizes them into a clean folder tree, writes complete tags and cover art, and keeps them safe for the long run. You manage everything from a web dashboard, and every archived podcast gets its own RSS feed you can listen to from any podcast app, including episodes the publisher has deleted.

- 📖 **Documentation:** [podvault.dev](https://podvault.dev/)
- ▶️ **Demo:** [demo.podvault.dev](https://demo.podvault.dev/)
- 🐳 **Docker image:** [`martitoci/podvault`](https://hub.docker.com/r/martitoci/podvault)
- 📄 [MIT License](LICENSE)

> [!WARNING]
> **PodVault is meant for your local or home network, not the public internet.** It hasn't been through a security audit, so don't expose it directly to the internet. To reach it from outside, use a VPN such as WireGuard or Tailscale. If port 8000 is reachable from other machines, turn on the login. See [Security](https://podvault.dev/docs/security/).

## Features

- **Any podcast feed:** RSS URLs or Apple Podcasts links, and OPML import/export to move subscriptions from or to any podcast app
- **Organized downloads:** configurable folder and file naming, the original RSS metadata saved per episode, cover art embedded
- **Any audio format:** MP3, M4A/M4B, Ogg/Opus, FLAC… with ID3 (MP3) or MP4 tags
- **Web interface:** a library that opens with your archive's health, download queue with pause/resume/cancel, per-podcast auto-refresh and auto-download of new episodes, activity log, storage health and an in-browser player
- **Archive safety:** SHA-256 integrity checks, episodes kept after they leave the feed, transcripts and chapters archived, JSON export, automatic database backups
- **Looks after itself:** notifications (ntfy or webhook), moved feeds followed automatically, a low-disk guard
- **Find anything:** search every episode in the library, and add podcasts by name
- **Your own podcast feeds:** one RSS feed per archived podcast, served from your copies
- **Optional login,** plus protection against forms sent from other websites

## Quick start

With Docker (images for `linux/amd64` and `linux/arm64`):

```bash
docker run -d --name podvault -p 8000:8000 -v ./data:/app/data \
  -e PODVAULT_USERNAME=admin -e PODVAULT_PASSWORD=change-me \
  --restart unless-stopped martitoci/podvault:latest
```

Or from this repository with `docker compose up -d --build`. Then open http://localhost:8000 and add a podcast by URL. Your database, downloads and `feeds.txt` live in `./data`.

From source (Python 3.8 or newer):

```bash
pip install -e .
podvault serve            # web interface on http://127.0.0.1:8000
podvault --help           # or use the command line
```

## Documentation

Everything is on **[podvault.dev](https://podvault.dev)**:

| Topic | Page |
|---|---|
| Install with Docker or from source | [Installation](https://podvault.dev/docs/installation/) · [Docker](https://podvault.dev/docs/docker/) |
| First steps | [Quick start](https://podvault.dev/docs/quick-start/) |
| The web interface | [Usage](https://podvault.dev/docs/usage/) |
| Every `podvault` command | [Command line](https://podvault.dev/docs/cli/) |
| `PODVAULT_*` environment variables | [Configuration](https://podvault.dev/docs/configuration/) |
| Listening from a podcast app | [Podcast feeds](https://podvault.dev/docs/podcast-feeds/) |
| Moving subscriptions in and out | [OPML](https://podvault.dev/docs/opml/) |
| Integrity checks, backups, export, copies on another disk | [Archive safety](https://podvault.dev/docs/archive-safety/) · [Copies on another disk](https://podvault.dev/docs/archive-safety/#copies-on-another-disk) |
| Login, sessions, feed tokens | [Security](https://podvault.dev/docs/security/) |
| Something isn't working | [Troubleshooting](https://podvault.dev/docs/troubleshooting/) |
| What changed in each version | [Release notes](https://podvault.dev/docs/release-notes/) |

## Development

```bash
pip install -e ".[test]"
pytest
```

Tests use a throwaway database and downloads folder and mock every network call, so they never touch your real library.

The CLI (`podvault/cli.py`) and the web interface (`podvault/web/`, FastAPI + Jinja) are thin layers over `podvault/services/`, which holds the business logic. Below it, `data/` parses feeds, `download/` fetches and tags files, and `database/` wraps SQLite.

- [ARCHITECTURE.md](ARCHITECTURE.md): how it's built, module by module
- [ROADMAP.md](ROADMAP.md): every phase and design decision, plus open items
- [Development guide](https://podvault.dev/docs/development/) on the website
- [RELEASING.md](RELEASING.md): the release checklist, from tests to Docker Hub and the website
- `requirements.txt` pins the Docker image's dependencies; regenerate and audit it before a release (command at the top of the file)

## License

PodVault is released under the [MIT License](LICENSE). Anyone can use, copy, modify and distribute it, including in their own projects, as long as they keep the copyright notice and credit: © Carlos Medina, [github.com/chmedinap/PodVault](https://github.com/chmedinap/PodVault).
