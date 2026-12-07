import asyncio, os, re, unicodedata
from typing import Literal
import litellm, requests
from urllib.parse import quote
from agents import Agent, ModelSettings, Runner
from agents.extensions.models.litellm_model import LitellmModel
from pydantic import BaseModel
from scoring import MODEL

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
- At most 3 contacts, the most likely hiring manager first, then recruiters / talent acquisition.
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
        # keep a person only if a Google source backs the sentence that names them
        if c.name and c.name.lower() in supported.lower() and not TOO_SENIOR.search(c.role):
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
    words = [w for w in words if len(w) > 1 and w not in ("dr", "mr", "mrs", "ms")]
    return (words[0], words[-1]) if len(words) >= 2 else (None, None)


def derive_pattern(email, first, last):
    local = email.split("@")[0].lower()
    for p in PATTERNS:
        if p.format(first=first, last=last, f=first[0], l=last[0]) == local:
            return p
    return None


def apply_pattern(pattern, first, last, domain):
    return pattern.format(first=first, last=last, f=first[0], l=last[0]) + "@" + domain


def tomba_find(first, last, domain, company):
    key, secret = os.environ.get("TOMBA_KEY"), os.environ.get("TOMBA_SECRET")
    if not key:
        return None
    params = {"first_name": first, "last_name": last}
    params.update({"domain": domain} if domain else {"company": company})
    r = requests.get("https://api.tomba.io/v1/email-finder", params=params,
                     headers={"X-Tomba-Key": key, "X-Tomba-Secret": secret}, timeout=20)
    if r.status_code != 200:      # bad key, quota used up...: don't remember this company as "unknown"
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
        if found is None:                      # no Tomba key: don't cache, try again next time
            formats_entry = None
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
        if c.get("email"):
            continue
        if fmt.get("pattern"):
            c["email"] = apply_pattern(fmt["pattern"], first, last, fmt["domain"])
            c["email_status"] = f"company format {fmt['pattern']} (unverified)"
        else:
            c["email"], c["email_status"] = "", "format unknown"
    return contacts

