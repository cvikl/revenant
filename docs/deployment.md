# Publication handoff

The source is ready for a public GitHub repository, but no repository or hosted service has been published by this session.

1. Publish the contents of the source package to a new **public GitHub** repository. Keep root `.kiro/`, `LICENSE`, `seed/`, `public/`, source, tests and build files. Do not upload `internal/`, `.cache/`, `.env*`, `node_modules/` or local credentials.
2. Deploy the repository as a Docker web service. `render.yaml` selects Render's Free plan and port 10000. Alternatively use the included Dockerfile on an existing authorized host.
3. Configure `GEMINI_API_KEY` as a private service environment variable for the live features shown in the demo. Without it, saved evidence works but live inference is disabled. Never put the key in Devpost, the repository or a frontend environment variable.
4. Open the public URL and check `/api/status`, the Lone Mountain case, one live reading and paired review. Confirm the deployment remains available during judging.
5. Upload the local demo to **public YouTube** and provide its URL, the GitHub URL and the working app URL in Devpost. Review the project description and Kiro write-up in the separate submission pack, then submit.

Render documents free Docker web services without a credit card, but free services sleep after 15 idle minutes and can take about a minute to wake. They have usage limits and no persistent disk; cache and per-process call counts reset at restarts. Saved evidence is part of the image. No paid plan or card is required by this configuration. Sources checked 4 December 2026: [Docker hosting](https://render.com/hosting/docker), [free-service limits](https://render.com/docs/free), [port binding](https://render.com/docs/web-services), [Blueprint schema](https://render.com/docs/blueprint-spec).

Kiroween requires public GitHub, an open-source license, root `.kiro/`, a working app URL, a public YouTube demo under three minutes and a Kiro usage write-up. Official deadline: 4 December 2026 at 14:00 PST / 23:00 CET. See the [event requirements](https://kiroween.devpost.com/) and [rules](https://kiroween.devpost.com/rules).
