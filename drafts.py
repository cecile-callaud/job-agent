import asyncio, re
from datetime import date, timedelta
from typing import Literal
from agents import Agent, ModelSettings, Runner
from agents.extensions.models.litellm_model import LitellmModel
from pydantic import BaseModel
from scoring import MODEL

MAX_ROUNDS = 3
LIMITS = {"linkedin": 200, "email": 700}     # 200 = LinkedIn note limit for free accounts
DEFAULT_RULES = """- Never ask for a call, a meeting or a coffee chat.
- End by offering to share the resume if they think the candidate could be a good fit.
- No generic enthusiasm ("I am passionate about...", "I would be thrilled..."): facts only.
- No em dash."""
BANNED = re.compile(r"\b(call|meeting|coffee|chat|zoom)\b|—|I am writing to|attached", re.I)


class Draft(BaseModel):
    subject: str    # "" for a LinkedIn note
    message: str


class Problem(BaseModel):
    quote: str      # the exact words of the message that cause the problem
    issue: str      # one short sentence


class Review(BaseModel):
    approved: bool
    problems: list[Problem]   # empty if approved


model = LitellmModel(model=MODEL, api_key="unused")
settings = ModelSettings(extra_args={"vertex_location": "global"})

generator = Agent(
    name="Message writer", model=model, model_settings=settings, output_type=Draft,
    instructions="""You write a short outreach message from a job candidate to someone at the hiring company.
- Name the exact job and company.
- Link ONE or TWO concrete facts from the candidate's CV to what this job needs. Never invent anything.
- Adapt to the reader: technical details for a hiring manager, a simpler and more human tone for a recruiter.
- Write naturally in the first person ("I built...", "At Tiffany, I..."), like a real person would.
  Open with something specific to the job, never "I am writing to...".
- Short sentences, one fact each. An email is 3 or 4 sentences. Nothing is attached: offer to share the resume.
- A LinkedIn note must stay under 180 characters: count them, and cut words if needed.
- If you get feedback from a reviewer, fix every point.""",
)

critic = Agent(
    name="Message reviewer", model=model, model_settings=settings, output_type=Review,
    instructions="""You review an outreach message written for a job candidate.
First, go through every claim about the candidate (numbers, tools, job titles, tasks such as "forecasting")
and look for it in the CV. A claim that is not clearly written in the CV is a problem, even if it sounds likely.
Reject the message if ANY of these is true:
- a claim about the candidate is not in the CV, or is exaggerated;
- it could be sent to any company (no concrete link between the CV and this job);
- it breaks one of the candidate's rules;
- it sounds robotic or unnatural.
Do NOT reject a message because the candidate lacks a skill the job asks for: the message must only
use what is in the CV, never add skills. Length is already checked, ignore it.
For each problem, copy the exact words of the message that cause it in "quote", then explain in "issue".
Approve only if there is no problem.""",
)


def code_checks(draft, kind, company):
    """Checks that don't need a model."""
    problems = []
    if company.split()[0].lower() not in draft.message.lower():
        problems.append(f"The message must name the company ({company}).")
    if len(draft.message) > LIMITS[kind]:
        problems.append(f"Too long: {len(draft.message)} characters, the limit is {LIMITS[kind]}.")
    if BANNED.search(draft.message):
        problems.append(f"Contains a banned word or an em dash: '{BANNED.search(draft.message).group(0)}'.")
    return problems


async def write_message(job, contact, kind, cv, rules):
    """Generator / critic loop: write, review, rewrite with the feedback (max 3 rounds)."""
    brief = (f"TYPE: {'LinkedIn connection note, max 200 characters, no subject' if kind == 'linkedin' else 'Email, max 700 characters, with a subject'}\n"
             f"TO: {contact['name']}, {contact['role']} at {job['company']} ({contact['kind']})\n"
             f"JOB: {job['title']} at {job['company']}\nJOB DESCRIPTION: {job['description'][:2500]}\n\n"
             f"CANDIDATE CV:\n{cv}\n\nCANDIDATE RULES:\n{rules}")
    history, feedback = [], ""
    for round_ in range(1, MAX_ROUNDS + 1):
        draft = (await Runner.run(generator, brief + feedback)).final_output
        problems = code_checks(draft, kind, job["company"])
        if not problems:
            review = (await Runner.run(critic, f"{brief}\n\nMESSAGE TO REVIEW:\n{draft.subject}\n{draft.message}")).final_output
            # keep only problems that point at words really in the message (the critic can be wrong too)
            text = f"{draft.subject} {draft.message}".lower()
            problems = [f'"{p.quote}": {p.issue}' for p in review.problems if p.quote and p.quote.lower() in text]
        history.append({"round": round_, "chars": len(draft.message), "problems": problems})
        if not problems:
            break
        feedback = "\n\nREVIEWER FEEDBACK ON YOUR LAST VERSION:\n" + "\n".join(f"- {p}" for p in problems)
    return {"company": job["company"], "job": job["title"], "contact": contact["name"], "type": kind,
            "subject": draft.subject, "message": draft.message, "rounds": history,
            "approved_by_critic": not problems,
            "status": "pending" if not problems else "needs your edit"}


async def write_all(favorites, cv, rules=DEFAULT_RULES):
    """One LinkedIn note per contact, plus an email when we have an address. All in parallel."""
    tasks = []
    for job in favorites:
        for contact in job["research"]["contacts"]:
            tasks.append(write_message(job, contact, "linkedin", cv, rules))
            if contact.get("email"):
                tasks.append(write_message(job, contact, "email", cv, rules))
    return await asyncio.gather(*tasks)


def build_todo(favorites):
    """Tomorrow's to-do: apply first, then connect, then email (a day later)."""
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    todo = []
    for job in favorites:
        todo.append({"date": tomorrow, "task": f"Apply: {job['title']} at {job['company']}", "link": job["url"], "done": ""})
        if not job["research"]["contacts"]:
            for label, link in job["research"]["people_searches"].items():
                todo.append({"date": tomorrow, "task": f"No contact found: look for the {label} at {job['company']}",
                             "link": link, "done": ""})
        for c in job["research"]["contacts"]:
            todo.append({"date": tomorrow, "task": f"Send LinkedIn request + note to {c['name']} ({job['company']})",
                         "link": c["linkedin_search"], "done": ""})
        todo.append({"date": tomorrow, "task": f"Check recent LinkedIn posts about the role at {job['company']}",
                     "link": job["research"]["posts_search"], "done": ""})
    return todo
