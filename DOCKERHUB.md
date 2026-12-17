# PodVault

**Self-hosted podcast archiver.** PodVault downloads podcast episodes from RSS feeds or Apple Podcasts links, organizes them into a clean folder tree, writes complete tags and cover art, and keeps them safe for the long run. You manage everything from a web dashboard, and every archived podcast gets its own RSS feed you can listen to from any podcast app, including episodes the publisher has deleted.

Images for `linux/amd64` and `linux/arm64` (Intel/AMD servers, Raspberry Pi, Apple Silicon, most NAS devices).

- 📖 **Documentation:** https://podvault.dev/
- ▶️ **Demo:** https://demo.podvault.dev/
- **Source:** https://github.com/chmedinap/PodVault (MIT)

> ⚠️ **PodVault is meant for your local or home network, not the public internet.** It hasn't been through a security audit, so don't expose it directly to the internet; to reach it from outside, use a VPN such as WireGuard or Tailscale. If port 8000 is reachable from other machines, turn on the login. More: https://podvault.dev/docs/security/

## Quick start

```bash
docker run -d --name podvault \
  -p 8000:8000 \
  -v ./data:/app/data \
  -e PODVAULT_USERNAME=admin \
  -e PODVAULT_PASSWORD=change-me \
  --restart unless-stopped \
  martitoci/podvault:latest
```

Or with Docker Compose:

```yaml
services:
  podvault:
    image: martitoci/podvault:latest
    ports:
      - "8000:8000"
    volumes:
      - ./data:/app/data
    environment:
      PODVAULT_USERNAME: admin
      PODVAULT_PASSWORD: change-me
    restart: unless-stopped
```

Open http://localhost:8000, add a podcast by URL (or import an OPML file), and start downloading.

## Data

Everything PodVault stores lives in `/app/data`: the database, the downloaded episodes (`downloads/`), your feed list (`feeds.txt`) and automatic database backups (`backups/`). Mount it as a volume so your library survives updates. To keep the audio on another disk, also mount e.g. `-v /mnt/media/podcasts:/app/data/downloads`.

## Configuration

All settings are optional `PODVAULT_*` environment variables. The ones most people need:

| Variable | Default | Purpose |
|---|---|---|
| `PODVAULT_USERNAME` / `PODVAULT_PASSWORD` | unset (no login) | Require a login for the web interface. Set both. |
| `PODVAULT_BASE_URL` | taken from each request | Public address for your podcast feeds, e.g. behind a reverse proxy |
| `PODVAULT_ALLOWED_HOSTS` | unset | Domain names you reach PodVault by (reverse proxy, own domain). IPs, `localhost` and `.local`-style names always work |
| `PODVAULT_NTFY_URL` / `PODVAULT_WEBHOOK_URL` | unset | Get notified about new downloads, failures, moved feeds, corrupt files, low disk |
| `PODVAULT_ALLOW_PRIVATE_FEEDS` | `false` | Accept feeds, and their audio, covers and transcripts, on your own network (`localhost`, `192.168.…`), e.g. a feed on your NAS |

Full list (backups, disk space, delays, timeouts, logging, paths): https://podvault.dev/docs/configuration/

## Updating

```bash
docker pull martitoci/podvault:latest
docker compose up -d
```

Your data in `/app/data` is untouched, and the database is backed up automatically before feed syncs. To stay on a release, use its version tag instead of `latest`. The image has a built-in `HEALTHCHECK` on `/healthz` (no login needed), and the CLI is available inside the container: `docker exec podvault podvault --help`.

## Tags

- `latest`: the most recent release
- `1.10.1`: page headings and landmarks for screen readers and a Skip to content link; Schedule rows save with a Save button instead of on every change; the player keeps playing across pages; covers come from your archive and load lazily; the cover route no longer reaches outside the downloads folder
- `1.10.0`: hourly or custom check intervals; Schedule sorts by column and edits several podcasts at once; the Queue, Library and Activity update on their own; First/Last and page numbers on podcast pages; the floating job notice can be turned off; a `PodVault/<version>` User-Agent (`PODVAULT_USER_AGENT` changes it); feeds on your own network by name need `PODVAULT_ALLOW_PRIVATE_FEEDS=true`
- `1.9.0`: each episode's XML file describes that episode (check old ones in Storage → Episode XML or with `podvault check-xml`); downloads no longer hold up adding podcasts; `migrate-layout` applies the filename template; the Queue keeps showing what's next
- `1.8.1`: a Content-Security-Policy, so scripts that a proxy or an attack slips into a page don't run
- `1.8.0`: podcasts whose feed has no episode IDs (LibriVox and others) archive each episode on its own; such episodes downloaded before go back to *not downloaded* after updating (the files stay)
- `1.7.0`: episodes whose feed GUID is a URL work again; auto-download fetches only new episodes (use *Download all pending* for a back catalog); audio, covers and transcripts on your own network need `PODVAULT_ALLOW_PRIVATE_FEEDS=true`; a Library that opens with your archive's health
- `1.6.0`: re-download asks before replacing a copy; no accidental duplicate podcasts; remove a podcast; works on phones and with the keyboard
- `1.5.0`: notifications (ntfy/webhook), archived transcripts and chapters, search every episode, add podcasts by name, moved feeds followed automatically, low-disk guard; CSRF tokens and allowed hosts (**if you use a domain name, set `PODVAULT_ALLOWED_HOSTS`**)
- `1.4.0`: re-point a podcast to a new feed URL; protection against forms sent from other websites; feeds on your own network need `PODVAULT_ALLOW_PRIVATE_FEEDS=true`
- `1.3.3`, `1.3.2`, `1.3.1`, `1.3.0`, `1.2.0`, `1.1.0`, `1.0.0`

What changed in each release: https://podvault.dev/docs/release-notes/

## License

MIT. Use, copy and modify it freely, as long as you keep the copyright notice and credit: © Carlos Medina, https://github.com/chmedinap/PodVault
