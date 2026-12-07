# Shortlist: a job-search agent that finds the offer, the people behind it, and drafts the outreach

**Live agent:** https://job-agent-618351900593.us-east1.run.app

Shortlist searches LinkedIn for offers posted recently that match a candidate's profile, keeps only the best ones
(scored on 100 against the CV), finds the hiring manager and a recruiter for each offer, guesses their email, and drafts
a LinkedIn note and an email for each person. Nothing is ever sent: the user reviews, edits and approves every message,
and tracks what they did (applied, contacted) in a tracker that is remembered across sessions and exports to Excel.

## How to use it

1. Open the link and click **Load the demo profile** (a fictional senior data scientist, Sam Rivera), or fill your own profile.
2. Click **Run the agent**. The steps appear live in the chat (about 1 to 4 minutes).
3. Review the offers and draft messages, approve or reject them, and talk to the agent in the chat.
4. Use **My tracker** (To-do, Offers, Contacts, Messages) and **Export to Excel**.

Use the same name every time: it is the key of your tracker and of the agent's memory.

## Three tasks for the grader

### Task 1: run the agent end to end
1. Open the link, click **Load the demo profile**, then **Run the agent**.
2. Wait until the chat says **"Done in ...s"** (under 5 minutes).

**You should see:** live steps in the chat (privacy check, LinkedIn search, filters, scoring, research sub-agents launched
in parallel, messages written), then up to 5 offer cards. Each card has a score on 100 with its breakdown (cv match, role,
sector, salary, language) and a one-sentence reason, up to 2 contacts with a LinkedIn search link and an email status, and a
LinkedIn note and an email for each contact. Each draft shows how many critic rounds it took and why earlier versions were
rejected. If no contact is found, the drafts are addressed to "[Name]" with LinkedIn search links to find the person.

### Task 2: human-in-the-loop and the chat agent
1. After Task 1, click **Approve** on one LinkedIn note.
2. Click **Mark as applied** on one offer.
3. In the chat, click a suggestion such as **"Make the note to ... more technical"**, or type
   *"I found Ryan Cole, Data Science Manager, for the first offer"*.
4. Unfold **"tool calls"** under the agent's answer.

**You should see:** the approved note appears in **My tracker > To-do** ("Send LinkedIn request + approved note to ...");
the offer shows "Applied" with today's date and its "Apply" task is ticked (ticking or unticking the task in the To-do does
the same in the other direction). The chat agent rewrites the note through the same generator / critic loop and the draft
updates in place, or adds Ryan Cole as a contact and writes his two messages. The unfolded section lists the tools it called
(e.g. `get_tracker`, `rewrite_message`, `add_contact`) with their arguments.

### Task 3: memory across sessions
1. After Task 1, copy the name shown in **Your name or email** (e.g. `demo-ab12`). Reload the page, paste the name back
   and click **Load my saved progress**.
2. Click **Load the demo profile** again, put back the same name, and click **Run the agent**.

**You should see:** after step 1, the agent says "Welcome back", lists the messages still waiting for approval and the
tracker comes back with its statuses. After step 2, the steps say "Skipped: N already seen (memory)": offers already scored
are never shown or scored again, so the new run only shows new offers (or says no new offer matched).

## Concepts used

| Concept | Group | Where |
|---|---|---|
| Structured output | Tools and Harnesses | `scoring.py` (`Score` model, `output_type=Score`), `contacts.py` (`Research`), `drafts.py` (`Draft`, `Review`) |
| Human-in-the-loop approval | Tools and Harnesses | `app.py` (`/drafts/...`), `drafts.py` (`todo_for_draft`): a message only reaches the to-do once approved; nothing is sent by the agent |
| Guardrails | Tools and Harnesses | `privacy.py`: emails, phone numbers and links are removed from the CV before it reaches the model (called in `pipeline.py`); `contacts.py` drops people not backed by a Google source; `scoring.py` and `drafts.py` check model claims in code (quotes must exist in the text) |
| RunContext / State | Tools and Harnesses | `chat.py`: `ChatContext` (user + tracker) passed to every tool through `RunContextWrapper` |
| Parallel fan-out | Multi-Agent | `contacts.py` (`research_offers`: one research sub-agent per favorite offer, `asyncio.gather`), `scoring.py` (`score_offers`), `drafts.py` (`write_all`) |
| Generator / Critic pattern | Multi-Agent | `drafts.py`: `generator` and `critic` agents, code checks (length, banned words, company name), up to 3 rounds; reference examples (`GOLDEN_EXAMPLES`) and the user's own writing sample guide both |
| Memory across sessions | Memory and Context | `store.py` (one tracker per user in Cloud Storage: `seen` offers, offers, contacts, drafts, to-do), used in `pipeline.py` (`find_offers(criteria, data["seen"])`) and `chat.py` |

## Architecture

- `pipeline.py`: the run, streamed to the page as events.
- `jobs.py`: LinkedIn public job search (no login) and the user's hard filters (city, date window, work type, years of
  experience, excluded companies and sectors, sponsorship). A time budget keeps the run under 5 minutes.
- `scoring.py`: offer scoring on 100 with Gemini (structured output).
- `contacts.py`: Google-search grounded research of hiring managers and recruiters, email formats (one Tomba lookup per company at most, then the company's format is reused; formats are also learned from addresses the user gives).
- `drafts.py`: LinkedIn notes and emails (generator / critic), to-do.
- `chat.py`: the chat agent and its tools (`get_tracker`, `rewrite_message`, `set_draft_status`, `mark_applied`,
  `mark_contacted`, `add_contact`, `update_contact`, `set_offer_email`).
- `store.py`: tracker storage and the formatted Excel export. `app.py`: FastAPI app. `static/index.html`: the page.

Model: Gemini (`vertex_ai/gemini-3.5-flash-lite`) through the OpenAI Agents SDK and LiteLLM, on Vertex AI.

## Run it locally

```bash
uv sync
export VERTEXAI_PROJECT=<your-gcp-project>
uv run uvicorn app:app --port 8000          # real run
MOCK=1 uv run uvicorn app:app --port 8000   # free test mode: fake LinkedIn, Gemini and Tomba
```

Optional: `TOMBA_KEY`, `TOMBA_SECRET` (email lookup), `BUCKET` (Cloud Storage bucket for trackers).

## Limits

- The free Tomba API allows 5 requests a day, so the agent uses at most 2 per run and 4 per day; without them, emails are
  guessed from known company formats or left for the user to fill in.
- LinkedIn rate-limits cloud servers: the agent retries with pauses and skips an offer it cannot read.
- Contact research relies on Google search through Gemini and varies from run to run; names without a source are dropped.
