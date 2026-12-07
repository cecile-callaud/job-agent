"""Command line version of the agent (for testing): uv run run.py <user> [--cached]"""
import asyncio, sys
from pipeline import run_agent
import store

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
    "premium": False,
    "cv": open("cv.txt").read(),
}


async def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    user = args[0] if args else "cecile"
    async for event in run_agent(user, criteria, cached="--cached" in sys.argv):
        if event["type"] == "log":
            print("·", event["text"])
            continue
        for job in event["favorites"]:
            print(f"\n{job['score']}/100 | {job['title']} | {job['company']}")
            for c in job["research"]["contacts"]:
                print(f"   {c['kind']}: {c['name']}, {c['role']} | {c['email'] or '-'} ({c['email_status']})")
        for d in event["drafts"]:
            print(f"\n[{d['type']}] to {d['contact']} ({d['company']}) | rounds: {len(d['rounds'])} | {d['status']}")
            for h in d["rounds"]:
                if h["problems"]:
                    print(f"   round {h['round']} rejected: {'; '.join(h['problems'])}")
            print("   " + (d["subject"] + "\n   " if d["subject"] else "") + d["message"])
        print(f"\ndone in {event['seconds']}s")
    open("tracker.xlsx", "wb").write(store.to_excel(store.load(user)))


asyncio.run(main())
