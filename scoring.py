import asyncio, os
from agents import Agent, ModelSettings, Runner, set_tracing_disabled
from agents.extensions.models.litellm_model import LitellmModel
from pydantic import BaseModel

MODEL = os.environ.get("MODEL", "vertex_ai/gemini-3.5-flash-lite")   # same setup as halftime-agent
THRESHOLD = 75
MAX_FAVORITES = 5
set_tracing_disabled(True)


class Score(BaseModel):
    cv_match: int   # 0-35
    role: int       # 0-25
    sector: int     # 0-20
    salary: int     # 0-10
    language: int   # 0-10
    language_quote: str   # exact words of the offer that mention a language, or ""
    reason: str     # one sentence


LIMITS = {"cv_match": 35, "role": 25, "sector": 20, "salary": 10, "language": 10}

scorer = Agent(
    name="Job scorer",
    instructions="""You score a job offer for a candidate. Use only what is written in the offer and the CV.
- cv_match (0-35): how well the candidate's experience and skills match the job's requirements.
- role (0-25): how close the job is to the target roles. Also judge the level: a job clearly below the
  candidate's experience (assistant, coordinator, entry level) gets at most 10.
- sector (0-20): how close the company's industry is to the target sectors.
- salary (0-10): 10 if the stated salary is at or above the minimum, 0 if it is below, 5 if no salary is stated.
- language (0-10): look only at the OFFER TEXT. 10 if it mentions one of the candidate's extra languages,
  5 if it mentions no language at all, 0 if it requires a language the candidate does not speak.
  The candidate speaking a language is not enough for 10: the offer must mention it.
- language_quote: copy the exact words of the offer that mention a language, or "" if there are none.
- reason: one short sentence explaining the score.""",
    model=LitellmModel(model=MODEL, api_key="unused"),
    model_settings=ModelSettings(extra_args={"vertex_location": "global"}),
    output_type=Score,
)


async def score_offer(job, criteria):
    prompt = f"""TARGET ROLES: {", ".join(criteria["titles"])}
TARGET SECTORS: {", ".join(criteria["sectors"])}
CANDIDATE EXPERIENCE: {criteria["years"]} years
MINIMUM SALARY: {criteria.get("min_salary") or "none"}
EXTRA LANGUAGES: {", ".join(criteria.get("languages", [])) or "none"}

CANDIDATE CV:
{criteria["cv"]}

JOB OFFER:
{job["title"]} at {job["company"]} ({job["location"]})
{job["description"][:6000]}"""
    score = (await Runner.run(scorer, prompt)).final_output
    # no language in the offer (or a quote we cannot find in it) -> neutral 5, like the salary
    if not score.language_quote or score.language_quote.lower() not in job["description"].lower():
        score.language = 5
    # keep each part inside its limit, then add them up in code (not by the model)
    job["details"] = {k: max(0, min(getattr(score, k), limit)) for k, limit in LIMITS.items()}
    job["score"] = sum(job["details"].values())
    job["reason"] = score.reason
    return job


async def score_offers(jobs, criteria):
    """Score every offer at the same time."""
    return await asyncio.gather(*(score_offer(job, criteria) for job in jobs))


def pick_favorites(jobs):
    """Up to 5 offers >= 75. If there are none, the 2 best, marked below threshold."""
    jobs = sorted(jobs, key=lambda j: j["score"], reverse=True)
    favorites = [j for j in jobs if j["score"] >= THRESHOLD][:MAX_FAVORITES]
    if favorites:
        return favorites, False
    return jobs[:2], True


if __name__ == "__main__":
    from jobs import find_offers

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
    offers, log = find_offers(criteria)
    scored = asyncio.run(score_offers(offers, criteria))
    favorites, below = pick_favorites(scored)
    print("dropped:", log)
    print("below threshold" if below else f"{len(favorites)} favorites")
    for job in favorites:
        print(f"- {job['score']}/100 | {job['title']} | {job['company']}")
        print("  ", job["details"], "|", job["reason"])
