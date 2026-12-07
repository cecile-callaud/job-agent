import asyncio, json, os, sys, time
from jobs import find_offers
from scoring import score_offers, pick_favorites
from contacts import research_offers, add_emails
from drafts import write_all, build_todo, DEFAULT_RULES
import store


async def run(user, criteria, cached=False):
    data = store.load(user)
    if cached and os.path.exists("offers_cache.json"):      # dev only: skip the slow LinkedIn step
        offers, log = json.load(open("offers_cache.json")), {"cached": True}
    else:
        offers, log = find_offers(criteria, data["seen"])
        json.dump(offers, open("offers_cache.json", "w"))
    scored = await score_offers(offers, criteria)
    favorites, below = pick_favorites(scored) if scored else ([], False)
    store.add_offers(data, favorites, below, scored)

    start = time.time()
    researches = await research_offers(favorites)          # parallel fan-out, one sub-agent per offer
    log["fan_out_seconds"] = round(time.time() - start)
    formats = store.load_formats()
    for job, research in zip(favorites, researches):
        add_emails(formats, job["company"], research["domain"], research["contacts"])
        job["research"] = research
        store.add_research(data, job, research)
    store.save_formats(formats)

    drafts = await write_all(favorites, criteria["cv"], criteria.get("rules", DEFAULT_RULES))   # generator / critic
    store.add_drafts(data, drafts, build_todo(favorites))
    store.save(user, data)
    return favorites, below, log, drafts


if __name__ == "__main__":
    criteria = {
        "location": "New York",
        "titles": ["retail pricing analyst", "merchandise planning analyst"],
        "sectors": ["luxury", "retail", "beauty"],
        "work_types": ["onsite", "hybrid", "remote"],
        "years": 3,
        "min_salary": 90000,
        "languages": ["French"],
        "exclude_companies": ["Ralph Lauren"],
        "needs_sponsorship": True,
        "cv": open("cv.txt").read(),
    }
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    user = args[0] if args else "cecile"
    favorites, below, log, drafts = asyncio.run(run(user, criteria, cached="--cached" in sys.argv))
    print("log:", log)
    print("below threshold" if below else f"{len(favorites)} favorites")
    for job in favorites:
        print(f"\n{job['score']}/100 | {job['title']} | {job['company']}")
        for c in job["research"]["contacts"]:
            print(f"   {c['kind']}: {c['name']}, {c['role']} | {c['email'] or '-'} ({c['email_status']})")
            print(f"      {c['linkedin_search']}")
        if not job["research"]["contacts"]:
            for label, link in job["research"]["people_searches"].items():
                print(f"   no contact found, search for the {label}: {link}")
        print(f"   dropped (no source or too senior): {job['research']['dropped_unsourced_or_senior']}")
        print(f"   posts: {job['research']['posts_search']}")
    print("\n===== DRAFTS =====")
    for d in drafts:
        print(f"\n[{d['type']}] to {d['contact']} ({d['company']}) | critic rounds: {len(d['rounds'])} | status: {d['status']}")
        for h in d["rounds"]:
            if h["problems"]:
                print(f"   round {h['round']} rejected: {'; '.join(h['problems'])}")
        print("   " + (d["subject"] + "\n   " if d["subject"] else "") + d["message"].replace("\n", "\n   "))
    open("tracker.xlsx", "wb").write(store.to_excel(store.load(user)))
    print("\ntracker saved to tracker.xlsx")
