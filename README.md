# Ticket Triage

Demo
https://ticket-triage-2cnfd50ie-achyuth-31-projects.vercel.app/static/index.html


A general-purpose customer support workbench. Paste a ticket or upload a CSV to classify the request, set urgency, route it to a team, and draft a first reply. The queue keeps results in SQLite for the browser’s workspace. Drafts can be edited and copied for agent review.

## Run locally on Windows

Extract the ZIP and open PowerShell in the folder that has this README.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The app starts in an explicitly labeled, rules-based demo mode. Each new browser workspace opens with 16 labeled synthetic tickets covering all four priorities. These starter tickets do not call Gemini. Use **Use a sample** for one ticket or **Download sample CSV** for 36 synthetic tickets across industries. Chart.js loads from a pinned CDN URL. The dashboard shows text counts when the CDN is unavailable.

For live inference, create a key in [Google AI Studio](https://aistudio.google.com/apikey), put it in `GEMINI_API_KEY` inside your local `.env`, and restart the app. The default model is `gemini-3.1-flash-lite`. You can set `GEMINI_MODEL` to another available Gemini model that supports structured output. Never commit the real `.env`.

## Push to GitHub and deploy

1. Create an empty **public** GitHub repository. In the extracted folder, run the following after replacing `YOUR_USERNAME`. Add all files, including `.gitignore` and `.env.example`. Git excludes the real `.env` and local SQLite data.

   ```powershell
   git init -b main
   git add .
   git status --short
   git commit -m "Build customer support ticket triage"
   git remote add origin https://github.com/YOUR_USERNAME/ticket-triage.git
   git push -u origin main
   ```

2. In [Render](https://dashboard.render.com/), create a **Web Service** from the GitHub repository. Choose **Python** and the **Free** instance. The repo also includes a `render.yaml` if you prefer importing a Blueprint.
3. Build command: `python -m pip install -r requirements.txt`. Start command: `waitress-serve --listen=0.0.0.0:$PORT --call app:create_app`. Set the health check path to `/health`.
4. In the service’s **Environment** settings, add `SECRET_KEY` (a random hex value) and, for Gemini, `GEMINI_API_KEY` and `TRIAGE_ACCESS_CODE`. Use a long random access code. You can generate random values locally with `python -c "import secrets; print(secrets.token_hex(32))"`. Give the evaluator the demo access code privately. The Gemini key stays on the server.
5. Deploy and check the Render URL. Submit one synthetic ticket, then a sample CSV. Confirm the result, chart counts, and reply review dialog. Submit the public GitHub and live Render URLs separately.

A Render free instance uses a temporary filesystem. The SQLite file can reset on sleep, restart, or redeploy. Reload the sample CSV to repopulate the demo. A local install keeps its database between restarts. Set a stable local `SECRET_KEY` to keep the browser’s existing workspace cookie usable across restarts. See [Render’s free hosting limits](https://render.com/docs/free).

## Deploy on Vercel

Import the GitHub repository into Vercel and use its Flask preset. Keep automatic system environment variables enabled so the runtime sets `VERCEL=1`. Use the repository root and default build settings. In Project Settings → Environment Variables, set a stable `SECRET_KEY`. For live Gemini add `GEMINI_API_KEY` and `TRIAGE_ACCESS_CODE` as server-side variables, then deploy the latest commit.

Vercel serves the page and its assets from `public/static`. The Flask function handles API requests and uses temporary SQLite storage. Ticket history and chart counts can reset across instances, cold starts, or redeploys. Use a fresh browser tab and sample data for a short demo. For persistent history on Vercel, use a database outside the function.

## Workflow and engineering choices

```mermaid
flowchart TD
    A["Paste ticket or upload CSV"] --> B["Check input and group up to five tickets"]
    B --> C["Gemini returns structured JSON"]
    C --> D{"Pydantic validates fields and routing"}
    D -->|Invalid, first attempt| C
    D -->|Invalid twice| E["Show error for the group"]
    D -->|Valid| F["Save group in SQLite"]
    F --> G["Filtered queue, charts, and reply review"]
```

| Decision | Reason |
|---|---|
| Python and Flask | Python is required by the brief. Its built-in CSV and SQLite modules cover parsing and persistence. Flask serves the API and browser assets in one deployment. |
| Gemini structured output and Pydantic | Gemini interprets natural language and drafts replies. Python enforces permitted values, exact fields, row count and order, and the category-to-team mapping. A malformed or invalid response gets one retry. |
| HTML, JavaScript, and Chart.js | The forms, queue filters, accessible text totals, and two charts fit a single browser page without a build pipeline. |
| SQLite with parameterized queries | One file covers the demo’s storage needs. Each valid group commits together, and a signed browser session isolates results by workspace. |

A calm report of unauthorized transfers is **P1 / Security & Fraud / Trust & Safety**. An angry routine delivery complaint can still be **P3 / Orders & Delivery / Operations**. Priority follows impact and time pressure. Sentiment records the customer's tone separately.

| Priority | Policy |
|---|---|
| P1 | Immediate safety concern, suspected active fraud or account takeover, or widespread outage. |
| P2 | A customer is blocked, has an urgent deadline, or reports a duplicate charge. |
| P3 | Routine issue or complaint without immediate impact. |
| P4 | General question, suggestion, or compliment without an active issue. |

The eight categories and routing rules are in `triage.py`. The UI parses at most 40 CSV tickets via the backend and submits groups of up to five. Nonblank bodies are limited to 2,000 characters. Invalid CSV rows are identified by line number. If a request fails partway through processing, earlier groups remain saved. Check the queue before retrying any rows after a lost connection.

## Evaluate accuracy and verify the build

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe evaluate.py --baseline
.\.venv\Scripts\python.exe evaluate.py
```

The 36 demo samples are separate from the 20 reference cases in `data/evaluation.csv`. The reference cases include ambiguous wording, a misleading instruction inside a ticket, and examples across service industries. The reference labels were assigned case by case during preparation with AI assistance. **Review them yourself before running the scored evaluation** so you can describe them as human-reviewed or hand-labeled. Fix disagreements before looking at model predictions and keep the label file frozen for the scored run.

`evaluate.py` compares predictions against those labels and prints category, priority, sentiment, team, and exact-match scores. Team is derived from the category reference and its score is correlated with category accuracy. The JSON report includes results and mistakes per ticket. The last command requires a working Gemini key and never silently uses the offline demo. The 20-case score describes this small reference set. Review drafts separately for relevance, tone, and unsupported promises.

The included offline baseline scored 55% category, 60% priority, 95% sentiment, 75% team, and 40% exact match on the draft reference labels. Its missed duplicate debit entry (E01) illustrates why the demo rules are limited. Record the separate Gemini score after a live run against reviewed labels.

## Security and judging walkthrough

- Start with a duplicate charge. Trace the message from the input through `app.py`, the prompt, and Pydantic validation in `triage.py`. Point out the category-to-team constraint.
- Upload the sample CSV and filter to P1 or P2. Open a reply, edit it, and copy it. The workflow stops at an agent-reviewed draft.
- Show `.env.example`, `.gitignore`, and `render.yaml`. Requests use a server-only key, and public Gemini use on Render or Vercel requires the access code. The browser renders text through safe DOM APIs, and SQLite writes use bound values. The database stores result fields, subjects, and ticket IDs, while the raw body goes to the configured inference engine.
- Use synthetic data in the public demo. A signed browser workspace cookie isolates demo data. A production rollout would need authenticated users, authorization, retention controls, and persistent hosting.
- Open the evaluation report, explain one real miss, and describe a prompt or labeling change you would test on fresh cases.

