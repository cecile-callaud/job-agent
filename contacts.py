import asyncio, os, re, unicodedata
from typing import Literal
import litellm, requests
from urllib.parse import quote
from agents import Agent, ModelSettings, Runner
from agents.extensions.models.litellm_model import LitellmModel
from pydantic import BaseModel
from scoring import MODEL

NOT_A_NAME = re.compile(r",|\b(director|manager|head|recruiter|talent|human|resources|team|department|lead|"
                        r"analyst|officer|associate|coordinator|unknown|n/a)\b", re.I)
TOO_SENIOR = re.compile(r"\b(chief|president|ceo|cfo|coo|cmo|chro|evp|svp|vice president|founder|owner)\b", re.I)
PATTERNS = ["{first}.{last}", "{f}{last}", "{first}{last}", "{first}_{last}", "{f}.{last}",
            "{first}{l}", "{first}", "{last}.{first}", "{last}{f}", "{last}"]


# ---------- 1. web search (Gemini + Google Search grounding) ----------

async def web_search(query):
    """Returns the answer and the parts of it that Google sources really support."""
    response = await litellm.acompletion(
        model=MODEL, messages=[{"role": "user", "content": query}],
        tools=[{"googleSearch": {}}], vertex_location="global",
    )
    meta = response._hidden_params.get("vertex_ai_grounding_metadata") or [{}]
    supports = [s["segment"].get("text", "") for m in meta for s in m.get("groundingSupports", [])]
    return response.choices[0].message.content or "", " ".join(supports)


def linkedin_people_search(*words):
    return "https://www.linkedin.com/search/results/people/?keywords=" + quote(" ".join(words))


def linkedin_posts_search(*words):
    return ("https://www.linkedin.com/search/results/content/?keywords=" + quote(" ".join(words))
            + "&sortBy=%22date_posted%22")


# ---------- 2. turn the search notes into a clean list (structured output) ----------

class Contact(BaseModel):
    name: str
    role: str
    kind: Literal["hiring manager", "recruiter", "other"]
    why: str           # one short sentence: why this person is relevant


class Research(BaseModel):
    company_domain: str     # e.g. "coach.com", or "" if unknown
    contacts: list[Contact]


extractor = Agent(
    name="Contact extractor",
    instructions="""From the search notes, extract the people relevant to the job.
- Keep only people who work at the hiring company, with their full name and current title.
- At most 2 contacts: the most likely hiring manager first, then one recruiter / talent acquisition person.
- The hiring manager is usually 1 or 2 levels above the job, in the same team (manager, senior manager, director).
  Skip C-level, presidents and EVPs unless the company is very small.
- company_domain: the company's main website domain (e.g. coach.com), or "" if unsure.
- Never invent a name.""",
    model=LitellmModel(model=MODEL, api_key="unused"),
    model_settings=ModelSettings(extra_args={"vertex_location": "global"}),
    output_type=Research,
)


async def research_offer(job):
    """One sub-agent per offer: Google search, then extraction, then grounding check."""
    query = (f"Search Google for people at {job['company']} who could be the hiring manager or the recruiter "
             f"for the job \"{job['title']}\" in {job['location']}. "
             f"Clues from the job description: {job['description'][:1500]}\n"
             f"Look for the manager or director of the team that hires (1 or 2 levels above the job) and for recruiters "
             f"or talent acquisition people. List up to 5 people with their full name and current job title, "
             f"only people you found in sources.")
    text, supported = await web_search(query)
    research = (await Runner.run(extractor, f"COMPANY: {job['company']}\nJOB: {job['title']}\n\n{text}")).final_output
    contacts = []
    for c in research.contacts:
        if len(contacts) == 2:     # 2 contacts per offer is enough, and keeps the run short
            break
        # keep a person only if a Google source backs the sentence that names them
        real_person = c.name and not NOT_A_NAME.search(c.name) and 2 <= len(c.name.split()) <= 4
        if real_person and c.name.lower() in supported.lower() and not TOO_SENIOR.search(c.role):
            contacts.append({**c.model_dump(), "linkedin_search": linkedin_people_search(c.name, job["company"])})
    return {
        "domain": research.company_domain,
        "contacts": contacts,
        "dropped_unsourced_or_senior": len(research.contacts) - len(contacts),
        "posts_search": linkedin_posts_search(job["company"], "hiring", job["title"]),
        # always give the user a way forward, even when no one was found
        "people_searches": {
            "recruiter": linkedin_people_search(job["company"], "talent acquisition recruiter"),
            "hiring manager": linkedin_people_search(job["company"], job["title"], "manager"),
        },
    }


async def research_offers(jobs):
    """Parallel fan-out: one research sub-agent per favorite offer."""
    return await asyncio.gather(*(research_offer(job) for job in jobs))


# ---------- 3. emails: 1 Tomba search per company, then reuse the company's format ----------

def name_parts(full_name):
    ascii_name = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-zA-Z\- ]", " ", ascii_name).lower().split()
    words = [w for w in words if w not in ("dr", "mr", "mrs", "ms")]
    # "V. Chandramouliswaran" -> ("v", "chandramouliswaran"): an initial is kept as the first name
    return (words[0], words[-1]) if len(words) >= 2 else (None, None)


def derive_pattern(email, first, last):
    local = email.split("@")[0].lower()
    for p in PATTERNS:
        if len(first) == 1 and "{first}" in p:     # only an initial: can't test patterns using the full first name
            continue
        if p.format(first=first, last=last, f=first[0], l=last[0]) == local:
            return p
    return None


def apply_pattern(pattern, first, last, domain):
    """None when the format needs the full first name and we only know an initial."""
    if len(first) == 1 and "{first}" in pattern:
        return None
    return pattern.format(first=first, last=last, f=first[0], l=last[0]) + "@" + domain


def learn_format(formats, company, full_name, email):
    """A real email given by the user teaches us the company's format for free (no Tomba credit)."""
    first, last = name_parts(full_name)
    key = company.lower()
    if first and "@" in email and not (formats.get(key) or {}).get("pattern"):
        pattern = derive_pattern(email, first, last)
        if pattern:
            formats[key] = {"pattern": pattern, "domain": email.split("@")[1], "from": email + " (given by the user)"}
            return pattern
    return None


TOMBA = {"left": 0, "used": 0, "error": ""}   # credits allowed for this run (set by the pipeline) + last error


def tomba_find(first, last, domain, company):
    key, secret = os.environ.get("TOMBA_KEY"), os.environ.get("TOMBA_SECRET")
    if not key or TOMBA["left"] <= 0:
        return None
    TOMBA["left"] -= 1
    TOMBA["used"] += 1
    params = {"first_name": first, "last_name": last}
    params.update({"domain": domain} if domain else {"company": company})
    r = requests.get("https://api.tomba.io/v1/email-finder", params=params,
                     headers={"X-Tomba-Key": key, "X-Tomba-Secret": secret}, timeout=20)
    if r.status_code != 200:      # bad key, quota used up...: don't remember this company as "unknown"
        try:
            detail = r.json().get("errors", {}).get("message") or r.text[:120]
        except ValueError:
            detail = r.text[:120]
        TOMBA["error"] = f"Tomba error {r.status_code}: {detail}"
        if r.status_code == 429:           # daily limit reached: no more calls in this run
            TOMBA["left"] = 0
        return None
    return r.json().get("data") or {}


def add_emails(formats, company, domain, contacts):
    """Fill each contact's email and email_status. `formats` is the per-company cache kept in the tracker."""
    key = company.lower()
    people = [(c, *name_parts(c["name"])) for c in contacts]
    people = [p for p in people if p[1]]
    if key not in formats and people:
        c, first, last = people[0]
        found = tomba_find(first, last, domain, company)
        if found is None:                      # no key, quota used up or error: don't cache, try again next time
            formats_entry = None
            if not os.environ.get("TOMBA_KEY"):
                why = "not looked up (no Tomba key)"
            elif TOMBA["error"]:
                why = TOMBA["error"]
            else:
                why = "not looked up (Tomba budget for this run reached)"
            for p in people:
                p[0]["email"], p[0]["email_status"] = "", why
        elif found.get("email"):
            email = found["email"]
            formats_entry = {"pattern": derive_pattern(email, first, last), "domain": email.split("@")[1], "from": email}
            c["email"], c["email_status"] = email, "verified (Tomba)"
        else:
            formats_entry = {"pattern": None, "domain": domain, "from": ""}
        if formats_entry is not None:
            formats[key] = formats_entry
    fmt = formats.get(key) or {}
    for c, first, last in people:
        if c.get("email") or c.get("email_status"):
            continue
        guess = apply_pattern(fmt["pattern"], first, last, fmt["domain"]) if fmt.get("pattern") else None
        if guess:
            c["email"], c["email_status"] = guess, f"company format {fmt['pattern']} (unverified)"
        elif fmt.get("pattern"):
            c["email"], c["email_status"] = "", f"format {fmt['pattern']} needs the full first name"
        else:
            c["email"], c["email_status"] = "", "format unknown"
    return contacts

