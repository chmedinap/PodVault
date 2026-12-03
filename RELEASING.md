# Releasing PodVault

Every step, in order. The website ([PodVault-web](https://github.com/chmedinap/PodVault-web)) is part of the release: its README has the details under "Release a new PodVault version".

## 1. Prepare

1. Regenerate and audit the pinned dependencies (the commands are at the top of `requirements.txt`). Commit if they changed.
2. Bump the version in **both** `setup.py` and `podvault/__init__.py`.
3. Document the change: a "Phase N" in `ROADMAP.md` (decisions), a section in `ARCHITECTURE.md` (how it's built), and `README.md`/`DOCKERHUB.md` if setup changed.

## 2. Check

1. Push to `main` and wait for the **Tests** workflow to be green. It runs the suite on Python 3.11 with `requirements.txt` (the image's exact versions) and on Python 3.8 (the oldest `python_requires`), and builds the image and checks that `/healthz` and the dashboard answer.
2. Build the image locally from this folder and try it with your real data before anything reaches Docker Hub:

   ```bash
   docker build -t podvault:rc .
   docker run --rm -p 8001:8000 -v "$PWD/data":/app/data podvault:rc
   ```

   Open `http://localhost:8001`, use the feature you changed, and check the logs for errors. `docker run --rm --entrypoint ls podvault:rc /app` must not list `tasks/`.

## 3. Publish

Only from the green commit:

```bash
git tag v<version> && git push origin v<version>
docker buildx build --platform linux/amd64,linux/arm64 \
  -t martitoci/podvault:<version> -t martitoci/podvault:latest --push .
```

Then pull `martitoci/podvault:<version>` and check that it starts (`/healthz` answers `ok`).

## 4. Website

In PodVault-web: `VERSION` (and `LATEST_FEATURE` for a feature release) in `src/consts.ts`, the release notes, the tag table in `docker.mdx`, and the docs page for what changed. Push to `main`; Netlify deploys it. Check podvault.dev shows the new version.

If an update needs something from users (a new variable, a changed default), say so at the top of the release notes.

## 5. Public demo

Update https://demo.podvault.dev to the new image (pinned by digest): the steps are in Carlos's private notes, `~/Documents/GitHub/demos-server/DEMO-RUNBOOK.md`. Then open the demo and play an episode.

## If a release is broken

1. Point `latest` back at the previous release, so new pulls get a working image:

   ```bash
   docker buildx imagetools create -t martitoci/podvault:latest martitoci/podvault:<previous>
   ```

2. Fix it and ship a patch release (`x.y.z+1`). Don't overwrite a published version tag.
3. Add a note to the release notes saying what broke and to use the previous tag or update to the patch.

Schema changes so far only add tables and columns, so an older release can open a newer database (checked: 1.4.0 runs on a database 1.5.0 created). A change that renames or removes one breaks that: say so in the release notes and tell users to run `podvault backup` first.
