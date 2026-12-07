import asyncio, re
from urllib.parse import quote
from datetime import date, timedelta
from typing import Literal
from agents import Agent, ModelSettings, Runner
from agents.extensions.models.litellm_model import LitellmModel
from pydantic import BaseModel
from scoring import MODEL

MAX_ROUNDS = 3
LIMITS = {"linkedin": 200, "linkedin_premium": 300, "email": 700}   # LinkedIn note: 200 free, 300 Premium
DEFAULT_RULES = """- Never ask for a call, a meeting or a coffee chat.
- End by offering to share my resume if they think I could be a good fit.
- No generic enthusiasm ("I am passionate about...", "I would be thrilled..."): facts only.
- Short, factual sentences, one fact each, not all starting with "I".
- In emails, offer references from my previous employers. Never attach a cover letter.
- No em dash."""
# Reference messages (fictional candidate) that follow the rules above: the quality bar, never to be copied.
GOLDEN_EXAMPLES = """LinkedIn note to a hiring manager:
Hi Sarah, I saw the Pricing Analyst opening on your team at Maison Verde. At Lumen Cosmetics I tracked prices on 3,000 SKUs in Power BI. Happy to share my resume if relevant.

LinkedIn note to a recruiter:
Hi Tom, I just applied to the Merchandise Planner role at Maison Verde: 3 years of retail planning in Excel and SQL. Happy to share my resume if I could be a good fit.

Email to a hiring manager:
Subject: Pricing Analyst application, 3 years in beauty pricing
Hi Sarah,
I applied to the Pricing Analyst role on your team at Maison Verde. At Lumen Cosmetics, I built the Power BI dashboard the team used to track prices and margins on 3,000 SKUs in 8 markets. I also automated our weekly competitor price checks in Python, which saved about 5 hours a week.
If you think I could be a good fit, I would be happy to share my resume, and references from my previous employers.
Best regards,
Sam Lee"""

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
- Greet with the first name only ("Hi Manish,"). If the recipient's name is "[Name]", write "Hi [Name],".
- If the first name is only an initial (e.g. "V. Chandramouliswaran"), greet with the name exactly as given:
  "Hello V. Chandramouliswaran,". Never guess a first name or a gender.
- Adapt to the reader: technical details for a hiring manager, a simpler and more human tone for a recruiter.
- Write naturally in the first person ("I built...", "At Tiffany, I..."), like a real person would.
  Open with something specific to the job, never "I am writing to...".
- Short sentences, one fact each. An email is 3 or 4 sentences. Nothing is attached: offer to share the resume.
- A LinkedIn note must stay well under its limit: count the characters, and cut words if needed.
- If you get feedback from a reviewer, fix every point.
- The REFERENCE EXAMPLES show the expected tone, length and structure: match their quality, never copy their facts.
- If the candidate gave a sample of their own writing, imitate its voice and phrasing (not its facts).""",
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
Use the REFERENCE EXAMPLES as the quality bar for tone, length and specificity.
Do NOT reject a message because the candidate lacks a skill the job asks for: the message must only
use what is in the CV, never add skills. Length is already checked, ignore it.
For each problem, copy the exact words of the message that cause it in "quote", then explain in "issue".
Approve only if there is no problem.""",
)


def code_checks(draft, limit, company):
    """Checks that don't need a model."""
    problems = []
    if company.split()[0].lower() not in draft.message.lower():
        problems.append(f"The message must name the company ({company}).")
    if len(draft.message) > limit:
        problems.append(f"Too long: {len(draft.message)} characters, the limit is {limit}.")
    if BANNED.search(draft.message):
        problems.append(f"Contains a banned word or an em dash: '{BANNED.search(draft.message).group(0)}'.")
    return problems


async def write_message(job, contact, kind, cv, rules, premium=False, style="", revise=None):
    """Generator / critic loop: write, review, rewrite with the feedback (max 3 rounds)."""
    limit = LIMITS["email"] if kind == "email" else LIMITS["linkedin_premium" if premium else "linkedin"]
    target = limit - 20
    brief = (f"TYPE: {f'LinkedIn connection note, max {target} characters, no subject' if kind == 'linkedin' else f'Email, max {target} characters, with a subject'}\n"
             f"TO: {contact['name']}, {contact['role']} at {job['company']} ({contact['kind']})\n"
             f"JOB: {job['title']} at {job['company']}\nJOB DESCRIPTION: {job['description'][:2500]}\n\n"
             f"CANDIDATE CV:\n{cv}\n\nCANDIDATE RULES:\n{rules}\n\nREFERENCE EXAMPLES:\n{GOLDEN_EXAMPLES}")
    if style.strip():
        brief += f"\n\nSAMPLE OF THE CANDIDATE'S OWN WRITING (copy the voice, not the facts):\n{style}"
    if revise:
        brief += f"\n\nPREVIOUS VERSION:\n{revise['previous']}\n\nTHE CANDIDATE ASKS: {revise['instructions']}"
    history, feedback = [], ""
    for round_ in range(1, MAX_ROUNDS + 1):
        draft = (await Runner.run(generator, brief + feedback)).final_output
        problems = code_checks(draft, limit, job["company"])
        if not problems:
            review = (await Runner.run(critic, f"{brief}\n\nMESSAGE TO REVIEW:\n{draft.subject}\n{draft.message}")).final_output
            # keep only problems that point at words really in the message (the critic can be wrong too)
            text = f"{draft.subject} {draft.message}".lower()
            problems = [f'"{p.quote}": {p.issue}' for p in review.problems if p.quote and p.quote.lower() in text]
        history.append({"round": round_, "chars": len(draft.message), "problems": problems})
        if not problems:
            break
        feedback = "\n\nREVIEWER FEEDBACK ON YOUR LAST VERSION:\n" + "\n".join(f"- {p}" for p in problems)
    return {"company": job["company"], "job": job["title"], "job_description": job["description"][:2500],
            "contact": contact["name"], "contact_id": contact.get("id", ""), "type": kind,
            "to_email": contact.get("email", "") if kind == "email" else "", "linkedin_search": contact.get("linkedin_search", ""),
            "contact_role": contact.get("role", ""), "contact_kind": contact.get("kind", ""),
            "subject": draft.subject, "message": draft.message, "rounds": history,
            "approved_by_critic": not problems,
            "status": "pending" if not problems else "needs your edit"}


async def write_all(favorites, cv, rules=DEFAULT_RULES, premium=False, style=""):
    """One LinkedIn note and one email per contact (even without an address: the user can find it). All in parallel."""
    tasks = []
    for job in favorites:
        contacts = job["research"]["contacts"] or [{   # nobody found: a ready-to-adapt draft for the hiring manager
            "name": "[Name]", "role": "hiring manager (not found yet)", "kind": "hiring manager",
            "linkedin_search": job["research"]["people_searches"]["hiring manager"]}]
        for contact in contacts:
            tasks.append(write_message(job, contact, "linkedin", cv, rules, premium, style))
            tasks.append(write_message(job, contact, "email", cv, rules, premium, style))
    return await asyncio.gather(*tasks)


async def revise_message(draft, instructions, cv, rules, premium=False, style=""):
    """Rewrite one draft on the user's request, through the same generator / critic loop."""
    job = {"title": draft["job"], "company": draft["company"], "description": draft.get("job_description", "")}
    contact = {"name": draft["contact"], "role": draft.get("contact_role", ""), "kind": draft.get("contact_kind", ""),
               "email": draft.get("to_email", ""), "linkedin_search": draft.get("linkedin_search", "")}
    previous = (draft["subject"] + "\n" if draft["subject"] else "") + draft["message"]
    new = await write_message(job, contact, draft["type"], cv, rules, premium, style,
                              revise={"previous": previous, "instructions": instructions})
    return new


def todo_for_draft(draft):
    """Human-in-the-loop: a message only reaches the to-do once the user approves it.
    LinkedIn notes are for tomorrow, emails for the day after (apply, connect, then email)."""
    if draft["type"] == "email":
        when = date.today() + timedelta(days=2)
        link = f"mailto:{draft['to_email']}?subject={quote(draft['subject'])}&body={quote(draft['message'])}"
        task = f"Email {draft['contact']} ({draft['company']})" + ("" if draft["to_email"] else ": find the address first")
    else:
        when = date.today() + timedelta(days=1)
        link = draft["linkedin_search"]
        task = f"Send LinkedIn request + approved note to {draft['contact']} ({draft['company']})"
    return {"date": when.isoformat(), "task": task, "link": link, "done": "", "contact_id": draft.get("contact_id", "")}


def build_todo(favorites):
    """Tomorrow's to-do: apply first, then check posts (contacts are added when their message is approved)."""
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    todo = []
    for job in favorites:
        todo.append({"date": tomorrow, "task": f"Apply: {job['title']} at {job['company']}", "link": job["url"], "done": "",
                     "offer_id": job["id"]})
        if not job["research"]["contacts"]:
            for label, link in job["research"]["people_searches"].items():
                todo.append({"date": tomorrow, "task": f"No contact found: look for the {label} at {job['company']}",
                             "link": link, "done": ""})
        todo.append({"date": tomorrow, "task": f"Check recent LinkedIn posts about the role at {job['company']}",
                     "link": job["research"]["posts_search"], "done": ""})
    return todo
