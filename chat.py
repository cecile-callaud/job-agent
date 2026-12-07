"""Chat agent: talks with the user about their tracker and acts on it through tools.
The user's name and tracker travel to every tool through the run context (RunContextWrapper)."""
from dataclasses import dataclass, field
from agents import Agent, ModelSettings, RunContextWrapper, Runner, function_tool
from agents.extensions.models.litellm_model import LitellmModel
import asyncio
import contacts
import store
from contacts import add_emails, learn_format, linkedin_people_search
from drafts import DEFAULT_RULES, revise_message, todo_for_draft, write_message
from scoring import MODEL


@dataclass
class ChatContext:
    user: str
    data: dict
    changed_drafts: list = field(default_factory=list)


def find_draft(data, draft_id):
    return next((d for d in data["drafts"] if d["id"] == draft_id), None)


@function_tool
def get_tracker(ctx: RunContextWrapper[ChatContext]) -> str:
    """Overview of the user's tracker: favorite offers with scores, draft messages with their id and status, to-do."""
    data = ctx.context.data
    offers = [f"- offer id {o.get('id')}: {o['title']} at {o['company']}, {o['score']}/100 ({o['details']}), "
              f"status {o.get('status', 'To apply')}. {o['reason']}" for o in data["offers"]]
    people = [f"- contact id {c.get('id')}: {c['name']}, {c['role']} at {c['company']} (offer: {c['job']}), "
              f"{c.get('status', '')}, email {c.get('email') or 'not found'}, "
              f"LinkedIn profile {c.get('linkedin_url') or 'missing'}" for c in data["contacts"]]
    drafts = [f"- id {d['id']}: {d['type']} to {d['contact']} ({d['company']}), status {d['status']}: {d['message']}"
              for d in data["drafts"]]
    todo = [f"- {t['date']}: {t['task']}{' (done)' if t['done'] else ''}" for t in data["todo"]]
    return (f"Offers already seen: {len(data['seen'])}\nFAVORITES:\n" + "\n".join(offers or ["none"])
            + "\nCONTACTS:\n" + "\n".join(people or ["none"])
            + "\nDRAFTS:\n" + "\n".join(drafts or ["none"]) + "\nTO-DO:\n" + "\n".join(todo or ["none"]))


@function_tool
async def rewrite_message(ctx: RunContextWrapper[ChatContext], draft_id: str, instructions: str) -> str:
    """Rewrite one draft message following the user's instructions (goes through the generator / critic loop)."""
    data, draft = ctx.context.data, find_draft(ctx.context.data, draft_id)
    if not draft:
        return f"No draft with id {draft_id}."
    profile = data.get("profile", {})
    new = await revise_message(draft, instructions, profile.get("cv", ""), profile.get("rules") or DEFAULT_RULES,
                               profile.get("premium", False), profile.get("style", ""))
    draft.update(subject=new["subject"], message=new["message"], rounds=new["rounds"], status=new["status"],
                 critic_rounds=len(new["rounds"]))
    ctx.context.changed_drafts.append(draft)
    return f"New version ({len(new['rounds'])} critic rounds, status {new['status']}):\n{new['subject']}\n{new['message']}"


@function_tool
def set_draft_status(ctx: RunContextWrapper[ChatContext], draft_id: str, status: str) -> str:
    """Approve or reject a draft. status must be "approved" or "rejected". Only call this when the user asks."""
    data, draft = ctx.context.data, find_draft(ctx.context.data, draft_id)
    if not draft or status not in ("approved", "rejected"):
        return "Unknown draft or status."
    draft["status"] = status
    if status == "approved":
        data["todo"].append(todo_for_draft(draft))
    ctx.context.changed_drafts.append(draft)
    return f"Draft {draft_id} is now {status}." + (" It was added to the to-do." if status == "approved" else "")


@function_tool
def mark_applied(ctx: RunContextWrapper[ChatContext], offer_id: str) -> str:
    """Record that the user applied to an offer (only when the user says so). Also ticks the 'Apply' task."""
    try:
        offer = store.set_applied(ctx.context.data, offer_id)
    except StopIteration:
        return f"No offer with id {offer_id}."
    return f"{offer['title']} at {offer['company']} is now marked as applied."


@function_tool
def mark_contacted(ctx: RunContextWrapper[ChatContext], contact_id: str) -> str:
    """Record that the user contacted someone (only when the user says so). Also ticks the matching task."""
    try:
        contact = store.set_contacted(ctx.context.data, contact_id)
    except StopIteration:
        return f"No contact with id {contact_id}."
    return f"{contact['name']} ({contact['company']}) is now marked as contacted."


@function_tool
async def add_contact(ctx: RunContextWrapper[ChatContext], offer_id: str, full_name: str, role: str = "",
                      kind: str = "hiring manager", linkedin_url: str = "", email: str = "") -> str:
    """Add a person the user found for an offer (full name, optional job title, kind = "hiring manager",
    "recruiter" or "other", optional LinkedIn profile URL and email). If no email is given, guess it from the
    company's email format. Then write a LinkedIn note and an email for them (generator / critic)."""
    data = ctx.context.data
    offer = next((o for o in data["offers"] if o.get("id") == offer_id), None)
    if not offer:
        return f"No offer with id {offer_id}."
    contact = {"name": full_name.strip(), "role": role or "unknown role", "kind": kind, "why": "Added by the user.",
               "linkedin_search": linkedin_people_search(full_name, offer["company"])}
    formats = store.load_formats()
    contacts.TOMBA.update(left=store.tomba_budget(20, per_run=1), used=0, error="")
    add_emails(formats, offer["company"], "", [contact])
    contact.setdefault("email", "")
    contact.setdefault("email_status", "full name needed to guess the email")
    store.save_formats(formats)
    store.record_tomba(contacts.TOMBA["used"])
    job = {"id": offer["id"], "title": offer["title"], "company": offer["company"], "description": offer.get("description", "")}
    store.add_research(data, job, {"contacts": [contact], "posts_search": offer.get("posts_search", "")})
    profile = data.get("profile", {})
    args = (profile.get("cv", ""), profile.get("rules") or DEFAULT_RULES, profile.get("premium", False), profile.get("style", ""))
    new = await asyncio.gather(write_message(job, contact, "linkedin", *args), write_message(job, contact, "email", *args))
    for d in data["drafts"]:      # the "[Name]" drafts for this offer are replaced by the real person's
        if d["company"] == offer["company"] and d["job"] == offer["title"] and d["contact"] == "[Name]":
            d["status"] = "replaced"
            ctx.context.changed_drafts.append(d)
    store.add_drafts(data, new, [])
    ctx.context.changed_drafts.extend(new)
    email = contact.get("email") or "no email found"
    return (f"Added {contact['name']} for {offer['title']} at {offer['company']} ({email}, {contact.get('email_status')}). "
            f"LinkedIn profile: {'saved' if linkedin_url else 'not given yet (ask the user for it)'}. "
            f"Wrote a LinkedIn note and an email, both waiting for approval:\n"
            + "\n\n".join(f"[{d['type']}] {d['subject']}\n{d['message']}" for d in new))


@function_tool
def update_contact(ctx: RunContextWrapper[ChatContext], contact_id: str, full_name: str = "", role: str = "",
                   linkedin_url: str = "", email: str = "") -> str:
    """Update a contact with information the user gives (corrected name, job title, LinkedIn profile URL, email).
    Leave a field empty to keep it. Their draft messages are updated too."""
    data = ctx.context.data
    contact = next((c for c in data["contacts"] if c.get("id") == contact_id), None)
    if not contact:
        return f"No contact with id {contact_id}."
    old_name = contact["name"]
    if full_name: contact["name"] = full_name
    if role: contact["role"] = role
    if linkedin_url: contact["linkedin_url"] = contact["linkedin_search"] = linkedin_url
    learned = None
    if email:
        contact["email"], contact["email_status"] = email, "given by the user"
        formats = store.load_formats()
        learned = learn_format(formats, contact["company"], contact["name"], email)
        if learned:
            store.save_formats(formats)
    for d in data["drafts"]:
        if d.get("contact_id") == contact_id or (d["contact"] == old_name and d["company"] == contact["company"]):
            d["contact"], d["linkedin_search"] = contact["name"], contact["linkedin_search"]
            if d["type"] == "email" and contact.get("email"):
                d["to_email"] = contact["email"]
            ctx.context.changed_drafts.append(d)
    return (f"Updated {contact['name']} ({contact['company']})."
            + (f" Learned the company's email format ({learned}) from this address, for future contacts." if learned else ""))


@function_tool
def set_offer_email(ctx: RunContextWrapper[ChatContext], offer_id: str, email: str) -> str:
    """Save a generic email address for an offer (e.g. careers@company.com) given by the user.
    Email drafts of this offer that have no address yet will use it."""
    data = ctx.context.data
    offer = next((o for o in data["offers"] if o.get("id") == offer_id), None)
    if not offer:
        return f"No offer with id {offer_id}."
    offer["generic_email"] = email
    updated = 0
    for d in data["drafts"]:
        if d["company"] == offer["company"] and d["job"] == offer["title"] and d["type"] == "email" and not d.get("to_email"):
            d["to_email"] = email
            if d["contact"] == "[Name]":
                d["message"] = d["message"].replace("[Name]", "Hiring Team")
            ctx.context.changed_drafts.append(d)
            updated += 1
    return f"Saved {email} for {offer['title']} at {offer['company']}; {updated} email draft(s) now use it."


assistant = Agent[ChatContext](
    name="Shortlist assistant",
    instructions="""You help a job seeker with the results of their job-search agent (offers, contacts, draft messages, to-do).
- Always call get_tracker first to see the current state. Refer to drafts by contact and company, not by id.
- To change a message, call rewrite_message, then show the new version.
- When the user found someone for an offer (even just a first name and a title), call add_contact: it writes
  the LinkedIn note and the email. If you only have a first name, use it as full_name. Then ask for their
  LinkedIn profile URL (and their last name if missing) so the tracker is complete.
- When the user gives new information about a contact (full name, title, LinkedIn URL, email), call update_contact.
  When they give a generic company address (careers@..., jobs@...), call set_offer_email.
- Approve or reject a draft, or mark an offer as applied / a contact as contacted, only when the user says so.
- To compare or prioritize offers, use the scores, their details and the statuses (applied, contacted).
- You never send anything: the user sends every message themselves.
- If the tracker is empty (no run yet), say so and tell the user to fill the profile on the left and press
  "Run the agent". You can still answer a general job-search question in a few sentences.
- Always answer in English, even if the user writes in another language. Be brief.""",
    model=LitellmModel(model=MODEL, api_key="unused"),
    model_settings=ModelSettings(extra_args={"vertex_location": "global"}),
    tools=[get_tracker, rewrite_message, set_draft_status, mark_applied, mark_contacted, add_contact,
           update_contact, set_offer_email],
)


async def chat(user, message, history):
    context = ChatContext(user=user, data=store.load(user))
    result = await Runner.run(assistant, history[-10:] + [{"role": "user", "content": message}], context=context)
    store.save(user, context.data)
    # the tool calls the agent made, shown (folded) under its answer
    calls, outputs = [], []
    for item in getattr(result, "new_items", []):
        raw = getattr(item, "raw_item", None)
        if getattr(item, "type", "") == "tool_call_item":
            calls.append({"tool": getattr(raw, "name", "?"), "arguments": getattr(raw, "arguments", "")})
        elif getattr(item, "type", "") == "tool_call_output_item":
            outputs.append(str(getattr(item, "output", ""))[:300])
    for call, out in zip(calls, outputs):
        call["result"] = out
    return {"reply": result.final_output, "drafts": context.changed_drafts, "tool_calls": calls}
