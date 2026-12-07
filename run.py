import asyncio, sys
from jobs import find_offers
from scoring import score_offers, pick_favorites
import store


def run(user, criteria):
    data = store.load(user)
    offers, log = find_offers(criteria, data["seen"])
    scored = asyncio.run(score_offers(offers, criteria))
    favorites, below = pick_favorites(scored) if scored else ([], False)
    store.add_offers(data, favorites, below, scored)
    store.save(user, data)
    return favorites, below, log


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
    user = sys.argv[1] if len(sys.argv) > 1 else "cecile"
    favorites, below, log = run(user, criteria)
    print("dropped:", log)
    print("below threshold" if below else f"{len(favorites)} favorites")
    for job in favorites:
        print(f"- {job['score']}/100 | {job['title']} | {job['company']}")
    open("tracker.xlsx", "wb").write(store.to_excel(store.load(user)))
    print("tracker saved to tracker.xlsx")
