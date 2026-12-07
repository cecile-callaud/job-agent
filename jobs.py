import re, time, html, requests

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
BASE = "https://www.linkedin.com/jobs-guest/jobs/api"
WORK_TYPE = {"onsite": "1", "remote": "2", "hybrid": "3"}
DEFAULT_EXCLUDED_SECTORS = ["bank", "insurance", "actuar", "mortgage", "derivative", "credit", "loan",
                            "underwrit", "investment", "capital", "consult", "staffing", "recruit"]
NO_SPONSORSHIP = re.compile(r"(will not|won't|unable to|not able to|cannot|can't|does not|do not) (provide )?sponsor|"
                            r"no (visa )?sponsorship|without (visa )?sponsorship|"
                            r"u\.?s\.? citizens? only|must be a u\.?s\.? citizen|green card|security clearance", re.I)
MAX_DESCRIPTIONS = 15
DESCRIPTIONS = {}     # job id -> text, shared by all users (filled from the tracker store)


def get(url, **params):
    """GET with pauses: LinkedIn often answers 429 to cloud servers."""
    for wait in (0, 3, 8, 15):
        time.sleep(wait)
        r = requests.get(url, headers=UA, params=params, timeout=15)
        if r.status_code != 429:
            return r
    return None


def clean(s):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or ""))).strip()


def search_jobs(keywords, location, hours=48, work_types=("onsite", "hybrid", "remote"), pages=2):
    """One LinkedIn search -> list of offers (id, title, company, location, posted, url)."""
    jobs = []
    for start in range(0, pages * 10, 10):
        r = get(f"{BASE}/seeMoreJobPostings/search", keywords=keywords, location=location,
                f_TPR=f"r{hours * 3600}", f_WT=",".join(WORK_TYPE[w] for w in work_types), start=start)
        if r is None or r.status_code != 200:
            break
        for card in re.findall(r"<li>(.*?)</li>", r.text, re.S):
            job_id = re.search(r"urn:li:jobPosting:(\d+)", card)
            title = re.search(r'base-search-card__title">(.*?)</h3>', card, re.S)
            company = re.search(r'base-search-card__subtitle">(.*?)</h4>', card, re.S)
            place = re.search(r'job-search-card__location">(.*?)</span>', card, re.S)
            posted = re.search(r'datetime="([^"]+)"', card)
            if not (job_id and title):
                continue
            jobs.append({
                "id": job_id.group(1),
                "title": clean(title.group(1)),
                "company": clean(company.group(1)) if company else "",
                "location": clean(place.group(1)) if place else "",
                "posted": posted.group(1) if posted else "",
                "url": f"https://www.linkedin.com/jobs/view/{job_id.group(1)}",
            })
        time.sleep(2)
    return jobs


def get_description(job_id):
    """Full text of an offer, or None if LinkedIn keeps refusing. Already-read offers come from the cache."""
    if job_id in DESCRIPTIONS:
        return DESCRIPTIONS[job_id]
    r = get(f"{BASE}/jobPosting/{job_id}")
    if r is None or r.status_code != 200:
        return None
    body = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', r.text, re.S)
    if body:
        DESCRIPTIONS[job_id] = clean(body.group(1))
        time.sleep(1)
    return DESCRIPTIONS.get(job_id)


def years_required(text):
    """Smallest 'X years' found in the description, or None."""
    found = [int(n) for n in re.findall(r"(\d{1,2})\+?\s*(?:-|to)?\s*\d*\s*years", text or "")]
    found = [n for n in found if n <= 20]
    return min(found) if found else None


def matches(words, text):
    return any(w.lower() in text.lower() for w in words if w.strip())


SEARCH_BUDGET = 150    # seconds for the LinkedIn step, so a whole run stays under 5 minutes


def find_offers(criteria, seen_ids=(), budget=SEARCH_BUDGET):
    """Search every target title, then apply the user's hard filters.
    Returns (offers kept with their description, log of what was dropped).
    Stops reading LinkedIn once the time budget is spent and keeps what it has."""
    deadline = time.time() + budget
    offers, log = {}, {"seen": 0, "company": 0, "sector": 0, "experience": 0, "sponsorship": 0, "no_description": 0,
                       "time_limit": False}
    for title in criteria["titles"][:3]:
        if time.time() > deadline - 60:        # keep at least 60s to read descriptions
            log["time_limit"] = True
            break
        for job in search_jobs(title, criteria["location"], hours=criteria.get("hours", 48), work_types=criteria["work_types"]):
            offers.setdefault(job["id"], job)

    candidates = []
    for job in offers.values():
        if job["id"] in seen_ids:
            log["seen"] += 1
        elif matches(criteria.get("exclude_companies", []), job["company"]):
            log["company"] += 1
        elif matches(criteria.get("exclude_sectors", DEFAULT_EXCLUDED_SECTORS), f"{job['title']} {job['company']}"):
            log["sector"] += 1
        else:
            candidates.append(job)

    kept = []
    for job in candidates[:MAX_DESCRIPTIONS]:
        if time.time() > deadline and job["id"] not in DESCRIPTIONS:
            log["time_limit"] = True
            continue
        job["description"] = get_description(job["id"])
        job["years_required"] = years_required(job["description"])
        if job["description"] is None:
            log["no_description"] += 1
        elif job["years_required"] is not None and job["years_required"] > criteria["years"] + 1:
            log["experience"] += 1
        elif criteria.get("needs_sponsorship") and NO_SPONSORSHIP.search(job["description"]):
            log["sponsorship"] += 1
        else:
            kept.append(job)
    return kept, log


if __name__ == "__main__":
    criteria = {
        "location": "New York",
        "titles": ["retail pricing analyst", "merchandise planning analyst"],
        "work_types": ["onsite", "hybrid", "remote"],
        "years": 3,
        "exclude_companies": ["Ralph Lauren"],
        "needs_sponsorship": True,
    }
    kept, log = find_offers(criteria)
    print("dropped:", log)
    print(len(kept), "offers kept")
    for job in kept[:5]:
        print("-", job["title"], "|", job["company"], "| years:", job["years_required"])
