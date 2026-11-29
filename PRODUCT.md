# Product

<!-- impeccable:product-schema 1 -->

Shared record for both repos: the app (`PodVault`) and its website and docs (`PodVault-web`, podvault.dev). Keep the two copies identical.

## Platform

web

## Users

Home-lab self-hosters. They run PodVault in Docker on a NAS or home server, add podcasts they don't want to lose, and expect it to run unattended. They open the web UI occasionally: to add a show, check what downloaded, look at storage or integrity, or play an episode. They're comfortable with Docker, environment variables and the command line.

## Product Purpose

PodVault archives podcasts for good. It downloads episodes from RSS feeds or Apple Podcasts links, organizes them into a folder tree, writes ID3/MP4 tags and cover art, verifies files with SHA-256, keeps episodes after they leave the feed, and serves the archive back as its own RSS feeds that any podcast app can play. Success means the user's archive is complete, intact and still playable years later, with no babysitting.

## Positioning

An archive, not a player. Podcast apps stream and forget; downloaders fetch files. PodVault keeps episodes permanently, proves they are intact (checksums), survives publishers deleting episodes or moving feeds, and gives the archive back as the user's own feeds.

## Operating Context

- Runs on a local or home network; not meant for the public internet (no security audit). Remote access via VPN (WireGuard, Tailscale). Optional login.
- Used through the web UI (FastAPI + Jinja, server-rendered) and the `podvault` CLI.
- Configured with `PODVAULT_*` environment variables; data lives in a mounted `./data` folder (SQLite database, downloads, `feeds.txt`).
- Distributed as the Docker image `martitoci/podvault` (amd64 + arm64) and from source (Python ≥3.8).
- The website (podvault.dev, Astro + Starlight) is marketing plus documentation, updated with every release.

## Capabilities and Constraints

- Add podcasts by RSS URL, Apple Podcasts link or name search; OPML import/export.
- Download queue with pause/resume/cancel, per-podcast auto-refresh, activity log, storage health, in-browser player that remembers position.
- Archive safety: SHA-256 integrity checks, deleted episodes kept, transcripts and chapters archived, JSON export, automatic database backups.
- Self-care: ntfy/webhook notifications, moved feeds followed automatically, low-disk guard.
- Library-wide episode search.
- Terminology: "archive", "library", "feed", "episode", "Source feed".
- All product copy (app UI and website) is in English.

## Brand Commitments

- Name: PodVault. Tagline: "Your podcasts, archived for good."
- Author: Carlos Medina. MIT license.
- Be honest about limits: the home-network-only security warning is part of the product's voice.

## Evidence on Hand

- Real app screenshots: `PodVault-web/src/assets/screenshots/` (outdated: missing 1.4.0/1.5.0 features such as Source feed, name search, transcripts card, Notifications in Settings).
- UI mockups: `PodVault/Redesign/`.
- Release notes for every version: `PodVault-web/src/content/docs/docs/release-notes.md`.
- No testimonials, user counts, benchmarks or press exist. Do not invent any.

## Product Principles

1. Permanence first: never lose or silently alter an archived episode.
2. Set and forget: it should run unattended and only ask for attention when something needs it.
3. Honest about state: show what's downloaded, what failed and why, and what's at risk.
4. Your copies, your feeds: the archive stays usable from any standard podcast app.
