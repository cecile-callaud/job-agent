"""The whole agent, as a stream of events the web page can show while it works."""
import asyncio, json, os, time
import jobs
import contacts
import store
from privacy import redact
from jobs import find_offers
from scoring import score_offers, pick_favorites
from contacts import research_offers, add_emails
from drafts import write_all, build_todo, DEFAULT_RULES


def log(text):
    return {"type": "log", "text": text}


async def run_agent(user, criteria, cached=False):
    start = time.time()
    data = store.load(user)
    criteria = {**criteria}
    criteria["cv"], removed = redact(criteria["cv"])         # guardrail: no personal contact details to the model
    if removed:
        yield log("Privacy: removed " + ", ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in removed.items())
                  + " from your CV before sending it to the model.")
    data["profile"] = {k: criteria.get(k) for k in ("cv", "rules", "premium", "style")}   # used later by the chat agent
    jobs.DESCRIPTIONS.update(store.load_descriptions())

    # 1. search LinkedIn + hard filters (sync code with pauses -> run it in a thread)
    hours = criteria.get("hours", 48)
    window = {24: "last 24 hours", 48: "last 48 hours", 168: "last week", 720: "last month"}.get(hours, f"last {hours} hours")
    yield log(f"Searching LinkedIn for {', '.join(criteria['titles'][:3])} in {criteria['location']}, posted in the {window}...")
    if cached and os.path.exists("offers_cache.json"):          # dev only
        offers, dropped = json.load(open("offers_cache.json")), {"cached": True}
    else:
        offers, dropped = await asyncio.to_thread(find_offers, criteria, data["seen"])
        json.dump(offers, open("offers_cache.json", "w"))
    store.save_descriptions(jobs.DESCRIPTIONS)
    yield log(f"{len(offers)} offers passed your filters. Skipped: {dropped.get('seen', 0)} already seen (memory), "
              f"{dropped.get('company', 0)} excluded companies, {dropped.get('sector', 0)} excluded sectors, "
              f"{dropped.get('experience', 0)} asking for more experience than you have, {dropped.get('sponsorship', 0)} no sponsorship, "
              f"{dropped.get('no_description', 0)} unreadable."
              + (" LinkedIn time limit reached: I kept what I had so the run stays under 5 minutes." if dropped.get("time_limit") else ""))

    # 2. score in parallel (structured output)
    yield log(f"Scoring {len(offers)} offers against your CV (structured output, in parallel)...")
    scored = await score_offers(offers, criteria) if offers else []
    favorites, below = pick_favorites(scored) if scored else ([], False)
    for job in favorites:
        job["search_window"] = window
    store.add_offers(data, favorites, below, scored)
    if not favorites:
        store.save(user, data)
        yield log("No new offer today. Try again tomorrow or widen your criteria.")
        yield {"type": "result", "favorites": [], "below": False, "drafts": [], "tracker": store.view(data),
               "seconds": round(time.time() - start)}
        return
    yield log(f"{len(favorites)} {'offers below the 75 threshold (best available)' if below else 'favorites (score >= 75)'}.")

    # 3. parallel fan-out: one research sub-agent per favorite
    yield log(f"Launching {len(favorites)} research sub-agents in parallel (Google search for hiring managers and recruiters)...")
    t = time.time()
    researches = await research_offers(favorites)
    contacts.TOMBA.update(left=store.tomba_budget(int(os.environ.get("TOMBA_MONTHLY_LIMIT", 20)), per_run=2,
                                             daily_limit=int(os.environ.get("TOMBA_DAILY_LIMIT", 4))), used=0, error="")
    formats = store.load_formats()
    for job, research in zip(favorites, researches):
        add_emails(formats, job["company"], research["domain"], research["contacts"])
        job["research"] = research
        store.add_research(data, job, research)
    store.save_formats(formats)
    store.record_tomba(contacts.TOMBA["used"])
    n_contacts = sum(len(r["contacts"]) for r in researches)
    yield log(f"{n_contacts} contacts found in {round(time.time() - t)}s (people without a Google source or too senior are dropped). "
              f"Tomba credits used: {contacts.TOMBA['used']} (email formats are reused across companies already seen)."
              + (f" {contacts.TOMBA['error']}" if contacts.TOMBA["error"] else ""))

    # 4. generator / critic for every message
    yield log("Writing LinkedIn notes and emails (generator / critic, up to 3 rounds each)...")
    drafts = await write_all(favorites, criteria["cv"], criteria.get("rules") or DEFAULT_RULES,
                             criteria.get("premium", False), criteria.get("style", ""))
    store.add_drafts(data, drafts, build_todo(favorites))
    store.save(user, data)
    rewrites = sum(len(d["rounds"]) - 1 for d in drafts)
    yield log(f"{len(drafts)} messages written, {rewrites} rewrites asked by the critic. Waiting for your approval.")

    for job in favorites:
        job.pop("description", None)
    yield {"type": "result", "favorites": favorites, "below": below, "drafts": drafts,
           "tracker": store.view(data), "seconds": round(time.time() - start)}
