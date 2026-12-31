# FinovaX | Local launch and deployment

For the hosted demo follow the [Render, Neon and Vercel guide](DEPLOY.md). The cloud build uses PostgreSQL with pgvector and Gemini embeddings. The local build keeps SQLite, Chroma and MiniLM.

This is an independent rebuild of [Pramodini005/FinovaX](https://github.com/Pramodini005/FinovaX/tree/ad0ad85249d15d34e81bc5881ea88d8111ed9259), based on commit ad0ad85 and the updated project report, particularly sections 4.4, 4.8, 4.9 and 5.14. The original repository and any existing deployment were left untouched. This copy includes application source, test fixtures and a compiled React client. Old patch scripts, database repair utilities, presentations and developer data are excluded.

## Start on Windows

1. Extract the entire ZIP to a short, writable path. Install 64-bit Python 3.11 if necessary.
2. Double-click **Start FinovaX.cmd**. The first run installs dependencies into a private virtual environment. Keep the terminal open. Internet access is needed for installation and the first download of the MiniLM model. Allow several minutes and several GB of disk space.
3. Open [FinovaX](http://127.0.0.1:8001) after startup. Register a new account. Stop the server with Ctrl+C before closing the window. The launch script keeps local data in runtime and creates a private .env on first use.

If port 8001 is already serving FinovaX, use that instance or stop it before launching another copy. The local review instance used during testing runs from a separate working directory. Its accounts and files are separate from this download.

For a manual launch from the extracted project root in PowerShell, use the following commands.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe run.py
~~~

## Walk through the report

1. In Documents, upload **backend/tests/data/meridian_financials_FY2024.xlsx**. Wait for completed status. The check used this exact fixture and found 20 records and 3 chunks.
2. In Overview, select the extracted company and expand Financial ratios. The sample current ratio is 1.20x, debt to equity is 3.40x and equity multiplier is 5.60x. Missing inputs in the ratio table appear as N/A. The report benchmarks are project assumptions.
3. In Financial Chat, ask about FY2024 revenue. Expand a citation for the source text and similarity. If several documents are indexed, select one in Source. Local chat can answer common line-item and ratio questions from matching statement rows and screen leverage, coverage and liquidity against project benchmarks. Try “What is the total revenue?”, “What is the debt-to-equity ratio?” and “What financial risks stand out?”. Source badges open the passages used. Free-form AI interpretation requires a configured model. Unsupported questions may return related passages only.
4. In Workflows, select the workbook, confirm FY2024 and request a liquidity, solvency and debt covenant review. Open **Review findings** and review the calculations, risk flags and policy findings in Approvals. Save a note and make a decision for each item. The final approval generates the report from the reviewed findings and notes. Any rejection or request for revision withholds the report for that run. Use **New run with these documents** to start a corrected analysis. Use **Retry after review** only if generation failed after saving all decisions.
5. Download HTML or PDF from the approved workflow. The Reports page lists approved runs. Previously generated reports without a complete approval history require a new run. For a two-year test, also upload **backend/tests/data/meridian_income_FY2023.csv**. Select both documents with FY2024 first, then FY2023. The sample revenue change is +13.64%.

Use sample data during evaluation. Deleting a document removes the library entry and associated index data. Existing conversations, checkpoints and generated reports can retain earlier excerpts.

## Model and email configuration

Run **Configure AI.cmd** locally to store either or both keys in the private .env file and choose one active provider. Restart FinovaX after saving. Use the model ID offered in your account. For OpenRouter choose a model with JSON schema support. The setup accepts a blank key to retain the previous one. For manual setup use LLM_PROVIDER=google with GOOGLE_API_KEY and LLM_MODEL, or LLM_PROVIDER=openrouter with OPENROUTER_API_KEY and OPENROUTER_MODEL. Use LLM_PROVIDER=local to disable remote interpretation.

The provider setting applies to all users. With Google primary, set OPENROUTER_FALLBACK=true for automatic OpenRouter backup. Both backup options default to false in the portable copy. Set GEMINI_FALLBACK=true to allow sending prompts and document excerpts to Gemini if OpenRouter fails. This affects all accounts. Leave it false to disable cross-platform retries. Each model attempt has a 15-second deadline. After a failure the remaining workflow stages prefer the backup provider. If neither provider responds, local screening remains available. OpenRouter itself routes prompts to inference providers. Queries, passages and document text for extraction may leave the machine. Only use data you are permitted to share. The health endpoint reports configuration, not credential validity.

Only set secrets on the backend. Never commit .env or place private keys in VITE variables. Restart after configuration changes.

- Set GOOGLE_API_KEY and LLM_MODEL together to a Gemini model enabled for your account that supports structured responses. The inherited default model name is unverified. With no key, local extraction, MiniLM retrieval, arithmetic, rule checks, review and exports remain available. Generated planning, narrative risk assessment and model-based verification are limited. Unverified claims are flagged for human review. With a key, selected passages and queries can be sent to the model provider.
- For reset emails set PUBLIC_URL to the HTTPS site origin, then SMTP_HOST, SMTP_PORT, SMTP_FROM and, when needed, SMTP_USER and SMTP_PASSWORD for STARTTLS. Recovery is disabled without configuration. Never enable DEBUG on a shared service.
- Keep backups of .env and runtime private. The generated JWT secret must stay stable across restarts.

## Rebuild or deploy

The bundled FastAPI service serves frontend/dist and /api together. Direct visits to React routes work without a separate rewrite rule. The original frontend already compiled locally. Its example pointed to port 8000 while the dev proxy used 8001. No original hosting logs were available to determine the exact cause of the deployment failure.

For development use Node 22, run npm ci and npm run dev from frontend, and start the API with run.py from the root. The dev proxy targets port 8001. Run npm run build and restart FastAPI to replace the packaged UI. If deploying the UI separately, build from frontend with VITE_API_URL set to the HTTPS backend origin. Publish dist, route application paths to index.html and set CORS_ORIGINS on FastAPI to the exact frontend origin. Rebuild after changing Vite variables.

For the combined Docker setup, use a Linux container host with persistent storage. First stop the local app if it is using port 8001. From the root run python configure.py, fill in the private .env, then run the following.

~~~sh
docker compose config --quiet
docker compose up --build -d
docker compose ps
~~~

Compose binds to loopback on port 8001. It runs PostgreSQL 15 with a named volume. The app uses embedded ChromaDB, SQLite graph checkpoints and uploads on the files volume. Use one app replica. A standalone Dockerfile deployment needs a writable /storage mount for UID 10001, a private JWT_SECRET_KEY of at least 32 characters, CORS_ORIGINS, PUBLIC_URL and optionally DATABASE_URL using postgresql+asyncpg. Without DATABASE_URL, the local SQLite database is used. Set PORT to the host's assigned port. The frontend is built during the container build.

Before public access, configure an HTTPS reverse proxy with adequate upload limits and timeouts, explicit origins, rate limits and appropriate registration controls. Test persistence after restarting, two-account separation, recovery email, consent for model processing, review and export on the target host. Check /api/health and a direct reload of /documents. Docker Compose configuration was validated. Docker Desktop's engine was offline, so image build and PostgreSQL execution still need a live test. Nothing has been published.

## Workflow updates

Use New run with these documents on a workflow detail page to reuse the document selection. Confirm the period and query, then click Execute Pipeline. Progress is polled during processing on a single server worker. Review findings on the detail page filters approvals to that run. The sidebar shows all pending workflows. Previous runs are not recalculated.

Risk screening uses the four project benchmarks (debt/equity below 2, interest coverage above 3, current ratio above 1.5, quick ratio above 1). It tests unrounded Decimal values. Missing or undefined ratios cannot trigger a threshold flag. Flags require verification, and they are not findings of contractual default. Verification runs in up to three concurrent groups of up to six claims sharing the same evidence. Incomplete responses require manual review.

## Verification

- Workflow update checks passed 106 backend tests excluding the separate HTTP authentication suite. An isolated Meridian run reached review in 38 seconds, including an actual OpenRouter timeout and Gemini recovery. The sample report was generated after test decisions. Timing is provider-dependent.

- The strict TypeScript and Vite production build passed. Chromium exercised account registration, XLSX upload, ratio display, citation expansion, page reloads and mobile navigation.
- The initial backend suite passed 105 tests with two warnings. Four additional statement-chat tests passed, along with a Chromium test of FY2024 revenue, debt-to-equity, risk benchmarks and an unsupported question without a Gemini key. Outdated tests were adapted for required user IDs, the new tenth ratio, current database queries, report-title capitalization and actual checkpoint resume. The original test assertions for tenant checks remain in place.
- A separate HTTP run against the packaged app checked two accounts, multi-turn retrieval, analytics and evidence isolation, all three approval outcomes, duplicate decisions, PDF and HTML export, two-year calculations and document deletion. The app used SQLite and local ChromaDB without a model key. No live Gemini or mail service was exercised. The report's latency, accuracy and retrieval benchmark claims were not independently reproduced.
- To repeat the HTTP check, use a disposable local instance and run .\.venv\Scripts\python.exe backend\smoke.py 8001 from the root. It creates test accounts and records.
- To repeat pytest, use a disposable copy with no production secrets. In two PowerShell terminals start in the root, activate the virtual environment or use its Python as below. The authentication tests require a loopback-only debug server to inspect temporary reset links. Stop it after testing.

~~~powershell
# Terminal 1
Set-Location backend
$env:DEBUG='true'
$env:JWT_SECRET_KEY=[guid]::NewGuid().ToString('N')
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8102 --no-access-log
~~~

~~~powershell
# Terminal 2
Set-Location backend
$env:FINOVAX_TEST_PORT='8102'
..\.venv\Scripts\python.exe -m pytest tests -q
~~~


## Checking the inputs before approval

Select one company and one consistent set of statements. For a full Meridian FY2024 review, select the FY2024 financial workbook, annual report and applicable policy. The sample income statement in INR crores describes a different dataset. Keep it separate from the USD workbook. If a previous upload was parsed by an older version, upload the original workbook again and select only the fresh copy.

The income statement alone lacks balance-sheet values for seven of the ten ratios. The review screen and report show missing fields or undefined calculations as N/A. Review also covers the difference between project screening thresholds and contractual terms. Confirm policy dates and the evidence for any authorization or disclosure before approving.
