# Deployment handoff

Revised release verified live on 4 December 2026, about 14:44 UTC. The earlier checks in this document were run from outside the host, without logging in.

## Current public deployment

- Revised release: verified live over HTTPS on the main domain. Backend prompt version `revenant-2`. Persistent budget cap of 50. Real-browser MCP coverage and 375px layout checked.
- Clean clone at commit 562039c was installed, the seed was regenerated, 239 tests passed and the build succeeded.
- App: https://vantapointlabs.com/revenant/ returns HTTP 200 and serves the Revenant single-page app.
- Status: https://vantapointlabs.com/revenant/api/status returns HTTP 200 with JSON. It reports `live_reading_enabled: false` until a confirmed free-tier Gemini key is configured.
- Source: https://github.com/cvikl/revenant is public. Its `LICENSE` file on `main` is the MIT License, copyright "Revenant contributors" (2026). The GitHub tree on `main` includes `.kiro/`, `render.yaml`, `Dockerfile` and `docs/deployment.md`.

Live inference is **disabled** on the public app. It stays disabled until a free-tier Gemini key is confirmed and set as a private environment variable. Do not describe live readings as enabled on the public app. Saved evidence works without a key. The live comparison in the demo video was recorded locally, not on the public app.

## How the public path is served

The public app runs as an isolated Docker container. The Revenant server (Python 3.12, identifying itself as `Revenant/0.1`) runs inside it. A Caddy instance on the host sits in front of it and answers with `via: 1.1 Caddy`.

The repository does not contain the Caddyfile. The behaviour below comes from observed responses, and the Caddy site block on the host should be checked directly:

- `https://vantapointlabs.com/revenant` returns a 308 redirect to `/revenant/`.
- `https://vantapointlabs.com/revenant/api/status` returns the app's JSON, so the `/revenant` prefix must be removed before the request reaches the container. A Caddy `handle_path /revenant/*` block with `reverse_proxy` to the container does this, because `handle_path` strips the matched prefix.
- `https://vantapointlabs.com/` is not the Revenant app. It returns HTTP 200 for another site, and `/api/status` on that root returns 404. Revenant only lives under `/revenant/`.

## Vite base path

The app builds with a base path set at build time. The repository's `vite.config.ts` sets no `base`, so the default is `/`.

- `npx vite build --base=/revenant/` writes `index.html` that loads `/revenant/assets/...`. The public page loads hashed files under `/revenant/assets/`. Asset names change per build, so this document does not pin them.
- `src/appPath.ts` prefixes `import.meta.env.BASE_URL` to every API call, so the base must match the public path at build time. A `/revenant/` build calls `/revenant/api/...`.
- A build with the default base writes `/assets/...` and calls `/api/...`. This is the root deployment. The root deployment is still supported, and it works when the app is served directly at `/` with no prefix.

The `Dockerfile` runs `npm run build` with no base argument, so an image built from it serves at the root. The public `/revenant/` build used the flag outside the Dockerfile. The Dockerfile does not yet accept a base argument. Adding one is a source change outside this document, and it is not made here.

## Running the Docker image

The Dockerfile builds the web app in one stage and runs `python3 -m server --host 0.0.0.0` in a Python 3.12 image as an unprivileged user. It exposes port 8000 by default. `render.yaml` sets `REVENANT_PORT=10000` for Render.

Environment:

- `GEMINI_API_KEY`: private server variable. Set it only when a free-tier key is confirmed. Never put it in the repository, Devpost, or any frontend variable.
- `REVENANT_MAX_MODEL_CALLS`: default 50 per process. The public release uses a persistent budget cap of 50.
- `REVENANT_MODEL_COOLDOWN`: default 10 seconds.
- `REVENANT_CACHE_DIR`: set to `/tmp/revenant-cache` in the image. The cache is not persistent, and call counts reset on restart.

Saved evidence is part of the image.

## Alternative host: Render

`render.yaml` describes a Render Docker web service on the Free plan, with a health check at `/api/status`. This is not the verified public host. The earlier version of this document cited Render's free-plan rules, and those were not re-checked in this pass. Before using Render, check the current free-plan limits on Render's own pages. Free services can sleep when idle and have no persistent disk.

## Repeat checks

Run these from any machine. Each check should return the value shown.

```
curl -sS -o /dev/null -w '%{http_code}\n' https://vantapointlabs.com/revenant/       # 200
curl -sS https://vantapointlabs.com/revenant/api/status                              # JSON, live_reading_enabled false until a key is set
curl -sS https://raw.githubusercontent.com/cvikl/revenant/main/LICENSE | head -1      # MIT License
curl -sS -o /dev/null -w '%{http_code}\n' https://github.com/cvikl/revenant          # 200
```

To check a base-path build locally, run `npx vite build --base=/revenant/ --outDir <temp dir> --emptyOutDir` and confirm that `index.html` references `/revenant/assets/`. Delete the temp directory afterwards.

Official event links and deadline: https://kiroween.devpost.com/ and https://kiroween.devpost.com/rules. Deadline: 4 December 2026, 14:00 PST / 23:00 CET.
