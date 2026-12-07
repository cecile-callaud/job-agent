"""MOCK=1: fake LinkedIn, Gemini and Tomba, to test the interface for free."""
import asyncio
from types import SimpleNamespace as S
import agents
import contacts, drafts, pipeline, scoring

FAKE_OFFERS = [
    ("m1", "Senior Data Scientist, Growth", "Etsy"),
    ("m2", "Senior Product Data Scientist", "Spotify"),
    ("m3", "Senior Data Scientist, Experimentation", "Peloton"),
]


def fake_find_offers(criteria, seen):
    jobs = [{"id": i, "title": t, "company": c, "location": "New York, NY", "posted": "2026-12-06",
             "url": "https://www.linkedin.com/jobs/", "description": "Fake description for mock mode."}
            for i, t, c in FAKE_OFFERS if i not in seen]
    return jobs, {"seen": len(FAKE_OFFERS) - len(jobs), "company": 1, "sector": 3, "experience": 6}


async def fake_research(job):
    await asyncio.sleep(1)
    people = [] if job["company"] == "Peloton" else [
        {"name": "Jane Doe", "role": "Data Science Manager", "kind": "hiring manager", "why": "Leads the team that posted the role."},
        {"name": "Tom Reyes", "role": "Technical Recruiter", "kind": "recruiter", "why": "Recruits for data roles."}]
    for p in people:
        p["linkedin_search"] = contacts.linkedin_people_search(p["name"], job["company"])
    return {"domain": job["company"].lower() + ".com", "contacts": people, "dropped_unsourced_or_senior": 0,
            "posts_search": contacts.linkedin_posts_search(job["company"], "hiring", job["title"]),
            "people_searches": {"recruiter": contacts.linkedin_people_search(job["company"], "recruiter"),
                                "hiring manager": contacts.linkedin_people_search(job["company"], "manager")}}


async def fake_run(agent, input, context=None, **kw):
    await asyncio.sleep(0.3)
    if agent is scoring.scorer:
        return S(final_output=scoring.Score(cv_match=30, role=22, sector=20, salary=5, language=5, language_quote="",
                                            reason="Mock score: strong planning and pricing match."))
    if agent is drafts.generator:
        import re
        email = "Email" in input.split("\n")[0]
        company = re.search(r"JOB: .* at (.+)", input).group(1).strip()
        return S(final_output=drafts.Draft(
            subject="Senior Data Scientist application, 4 years in product data science" if email else "",
            message=(f"Hi Jane, I applied to the senior data scientist role on your team at {company}. At Brightpath, I designed 30+ A/B tests, one lifting conversion by 12%. "
                     "If you think I could be a good fit, I would be happy to share my resume." if email else
                     f"Hi Jane, I applied to the senior data scientist role at {company}. I ran 30+ A/B tests at Brightpath. Happy to share my resume if relevant.")))
    if agent is drafts.critic:
        return S(final_output=drafts.Review(approved=True, problems=[]))
    # chat assistant
    n = len(context.data["drafts"]) if context else 0
    return S(final_output=f"(Mock mode) I can see {n} draft messages in your tracker. With the real model I would act on: \"{input[-1]['content']}\".",
             new_items=[S(type="tool_call_item", raw_item=S(name="get_tracker", arguments="{}")),
                        S(type="tool_call_output_item", output=f"Offers already seen: 3 ... DRAFTS: {n} ...")])


def install():
    pipeline.find_offers = fake_find_offers
    pipeline.research_offers = lambda jobs: asyncio.gather(*(fake_research(j) for j in jobs))
    contacts.tomba_find = lambda first, last, domain, company: (
        {"email": f"{first}.{last}@{company.lower()}.com"} if company != "Spotify" else {})
    agents.Runner.run = fake_run
