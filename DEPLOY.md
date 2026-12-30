# FinovaX demo on free plans

Use synthetic data only. The login page is public. Registration requires a private invite code. This build keeps the local version separate and starts with an empty database. No local accounts or keys migrate. The previous audit found review and numerical edge cases, including a missing confidence-only escalation. Do not rely on the results for real financial decisions.

## 1. Neon Free

Create a dedicated database in a new [Neon Free project](https://console.neon.tech/). Open Connect, turn connection pooling off, choose the owner role and copy the direct PostgreSQL URL. Keep the SSL options. Use the raw URL beginning with `postgresql://` without shell commands or quote marks. The app creates tables and enables the vector extension on startup. Use a different database from the local Compose project.

## 2. Render Free

[Open the Render Blueprint](https://render.com/deploy?repo=https://github.com/RahulSavla/finovax) or go to New > Blueprint and select RahulSavla/finovax on main. The root render.yaml requests a single free web service. Confirm the plan is Free and no paid resources are selected.

Set these private values only on Render.

| Name | Value |
| --- | --- |
| DATABASE_URL | Direct Neon URL |
| GOOGLE_API_KEY | Gemini free-tier key for search and interpretation |
| OPENROUTER_API_KEY | OpenRouter key for the openrouter/free chat fallback |

Render generates JWT_SECRET_KEY and REGISTRATION_CODE. Keep the JWT secret private. Reveal the invite code in Environment when registering a demo account and rotate it after inviting reviewers. Rotation prevents new registrations with the old code. Existing accounts stay active.

Wait for a successful deployment. Copy the actual HTTPS origin with no trailing slash. Open its /api/health endpoint. A 404 at the backend root is normal. The health endpoint checks settings, not provider quotas.

## 3. Vercel Hobby

[Import the same GitHub repository](https://vercel.com/new) under your personal Hobby account for noncommercial use. Choose the frontend root directory, Vite preset, npm run build and dist output. Set VITE_API_URL in Production to the HTTPS Render origin without /api. Deploy. Vercel reads frontend/vercel.json for page refreshes. Never put secrets in VITE variables.

On Render under Environment, add PUBLIC_URL and CORS_ORIGINS with the same stable Vercel production origin, including https:// and no trailing slash. Save and redeploy. If the API URL changes later, rebuild Vercel with the new value. Leave SMTP off for this demo. Email password reset will be unavailable.

## 4. Verify

1. Wait for the backend to wake. Register on the Vercel site using the invite code. Refresh /documents.
2. Upload backend/tests/data/meridian_financials_FY2024.xlsx. Check the status is completed, revenue is 125,000,000 and a chat answer has a spreadsheet citation.
3. Start a risk and covenant review. Before deciding, restart the Render service and verify pending reviews and the original file's citations remain. Test export after approval.
4. Check the provider dashboards for quota use. Stay on free plans and leave paid top-ups off. Stop if a provider requests a paid upgrade.

## Demo limits and storage

Render's filesystem is temporary. The cloud image uses the local filesystem for parsing only. PostgreSQL stores original files, financial data, chat, reports, approval checkpoints and 384-dimensional pgvector embeddings. Changing embedding models requires reindexing. Deleting a file removes its original and vectors, but earlier chats, reports and checkpoints can retain excerpts. Delete the isolated demo database when retiring the demo if you no longer need it.

The cloud limit is 3 MB per file, 16 MB expanded Office content and 200 chunks. Keep to small sample documents and one workflow at a time. Render Free can sleep after 15 minutes idle. Free quotas and memory limits can interrupt a workflow. Search sends document chunks and queries to Google. OpenRouter fallback applies to interpretation only and can send excerpts to another provider. An unavailable embedding API can prevent upload or search. See [Render limits](https://render.com/docs/free), [Neon plans](https://neon.com/pricing), [Vercel plans](https://vercel.com/docs/plans) and [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing).

For a disposable local cloud test use Dockerfile.render with a separate PostgreSQL database supporting pgvector, the three secrets above, a random JWT_SECRET_KEY of at least 32 characters and REGISTRATION_CODE of at least 16. Bind the container port 10000 to loopback only. To exercise the HTTP smoke test set SMOKE_INVITE to the disposable registration code and SMOKE_RESTART=1, then run python backend/smoke.py 10000. Restart the container when prompted. The script creates test accounts and makes review decisions.
