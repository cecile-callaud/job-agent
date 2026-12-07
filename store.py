"""The tracker: one JSON per user (memory across sessions), exported to Excel on demand.
Locally it is saved in ./data/. On Cloud Run, set BUCKET to save it in Cloud Storage."""
import io, json, os, re, uuid
from datetime import date
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

BUCKET = os.environ.get("BUCKET")
EMPTY = {"seen": {}, "offers": [], "contacts": [], "drafts": [], "todo": []}

# Excel export: (tab, list in the tracker, [(header, key, width)])
SHEETS = [
    ("Offers", "offers", [("Found", "date", 11), ("Score", "score", 7), ("Job", "title", 34), ("Company", "company", 20),
                          ("Location", "location", 18), ("Posted", "posted", 11), ("Search window", "search_window", 14), ("Status", "status", 18),
                          ("Why this score", "reason", 50), ("Score details", "details", 34),
                          ("Generic email", "generic_email", 26),
                          ("Offer", "url", 10), ("Recent posts", "posts_search", 12)]),
    ("Contacts", "contacts", [("Found", "date", 11), ("Company", "company", 20), ("Job", "job", 30), ("Name", "name", 20),
                              ("Role", "role", 30), ("Type", "kind", 15), ("Status", "status", 16), ("Email", "email", 30),
                              ("Email source", "email_status", 30), ("LinkedIn profile", "linkedin_url", 12),
                              ("LinkedIn search", "linkedin_search", 12)]),
    ("Messages", "drafts", [("Written", "date", 11), ("Company", "company", 20), ("To", "contact", 20), ("Type", "type", 10),
                            ("Status", "status", 14), ("Subject", "subject", 30), ("Message", "message", 70),
                            ("Critic rounds", "critic_rounds", 8)]),
    ("To-do", "todo", [("Date", "date", 11), ("Task", "task", 60), ("Done", "done", 8), ("Link", "link", 10)]),
]
GREEN, GOLD, INK = "0F4C3A", "B08D57", "1D1B18"


def _path(user):
    return f"{re.sub(r'[^a-z0-9]+', '-', user.lower()).strip('-')}.json"


def load(user):
    data = {}
    if BUCKET:
        from google.cloud import storage
        blob = storage.Client().bucket(BUCKET).blob(_path(user))
        if blob.exists():
            data = json.loads(blob.download_as_text())
    elif os.path.exists(os.path.join("data", _path(user))):
        data = json.load(open(os.path.join("data", _path(user))))
    for key, empty in EMPTY.items():      # older trackers may miss a list
        data.setdefault(key, type(empty)())
    # older trackers may miss ids or statuses: fill them so buttons and the tracker always work
    for o in data["offers"]:
        o.setdefault("id", uuid.uuid4().hex[:8]); o.setdefault("status", "To apply"); o.setdefault("posted", "")
    for c in data["contacts"]:
        c.setdefault("id", uuid.uuid4().hex[:8]); c.setdefault("status", "Not contacted")
        c.setdefault("linkedin_search", ""); c.setdefault("email_status", "")
    for d in data["drafts"]:
        d.setdefault("id", uuid.uuid4().hex[:8]); d.setdefault("rounds", []); d.setdefault("status", "pending")
        d.setdefault("to_email", ""); d.setdefault("subject", ""); d.setdefault("linkedin_search", "")
    for t in data["todo"]:
        t.setdefault("done", ""); t.setdefault("link", "")
    return data


def save(user, data):
    text = json.dumps(data, indent=1)
    if BUCKET:
        from google.cloud import storage
        storage.Client().bucket(BUCKET).blob(_path(user)).upload_from_string(text, "application/json")
    else:
        os.makedirs("data", exist_ok=True)
        open(os.path.join("data", _path(user)), "w").write(text)


def view(data):
    """What the web page needs to draw the tracker."""
    return {k: data[k] for k in ("offers", "contacts", "drafts", "todo")} | {"seen": len(data["seen"])}


def add_offers(data, favorites, below, scored):
    today = date.today().isoformat()
    for j in favorites:
        data["offers"].append({
            "id": j["id"], "date": today, "score": j["score"], "title": j["title"], "company": j["company"],
            "location": j["location"], "posted": j["posted"][:10], "url": j["url"],
            "details": ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in j["details"].items()),
            "reason": j["reason"], "below_threshold": "yes" if below else "", "status": "To apply",
            "description": (j.get("description") or "")[:3000], "search_window": j.get("search_window", ""),
        })
    # every scored offer is remembered, so the next run never scores it again
    for j in scored:
        data["seen"][j["id"]] = today


def load_descriptions():
    return load("_shared_descriptions").get("descriptions", {})


def save_descriptions(descriptions):
    data = load("_shared_descriptions")
    data["descriptions"] = descriptions
    save("_shared_descriptions", data)


def tomba_budget(monthly_limit, per_run, daily_limit=4):
    """How many Tomba credits this run may use. The free plan allows 5 API requests a day and 25-50 a month:
    we keep a margin on both."""
    used = load("_shared_tomba").get("used", {})
    month = used.get(date.today().strftime("%Y-%m"), 0)
    day = used.get(date.today().isoformat(), 0)
    return max(0, min(per_run, monthly_limit - month, daily_limit - day))


def record_tomba(n):
    data = load("_shared_tomba")
    for key in (date.today().strftime("%Y-%m"), date.today().isoformat()):
        data.setdefault("used", {})[key] = data.get("used", {}).get(key, 0) + n
    save("_shared_tomba", data)


def load_formats():
    """Company email formats are shared by all users: a format found once is never paid for again."""
    return load("_shared_email_formats").get("formats", {})


def save_formats(formats):
    data = load("_shared_email_formats")
    data["formats"] = formats
    save("_shared_email_formats", data)


def add_research(data, job, research):
    today = date.today().isoformat()
    for c in research["contacts"]:
        c["id"], c["status"] = uuid.uuid4().hex[:8], "Not contacted"
        data["contacts"].append({"date": today, "company": job["company"], "job": job["title"], **c})
    for o in data["offers"]:
        if o.get("id") == job["id"]:
            o["posts_search"] = research["posts_search"]


def _offer_tasks(data, offer):
    return [t for t in data["todo"] if t.get("offer_id") == offer["id"]
            or (t["task"].startswith("Apply:") and offer["title"] in t["task"] and offer["company"] in t["task"])]


def _contact_tasks(data, contact):
    return [t for t in data["todo"] if "LinkedIn request" in t["task"]
            and (t.get("contact_id") == contact["id"] or (contact["name"] in t["task"] and contact["company"] in t["task"]))]


def set_applied(data, offer_id, applied=True):
    """Applied <-> the offer's 'Apply' task in the to-do stay in sync."""
    offer = next(o for o in data["offers"] if o.get("id") == offer_id)
    offer["status"] = f"Applied {date.today().isoformat()}" if applied else "To apply"
    for t in _offer_tasks(data, offer):
        t["done"] = "yes" if applied else ""
    return offer


def set_contacted(data, contact_id, contacted=True):
    """Contacted <-> the contact's 'LinkedIn request' task in the to-do stay in sync."""
    contact = next(c for c in data["contacts"] if c.get("id") == contact_id)
    contact["status"] = f"Contacted {date.today().isoformat()}" if contacted else "Not contacted"
    for t in _contact_tasks(data, contact):
        t["done"] = "yes" if contacted else ""
    return contact


def toggle_todo(data, index):
    """Ticking a task also updates the tracker: 'Apply' -> offer applied, 'LinkedIn request' -> contact contacted."""
    task = data["todo"][index]
    done = not task["done"]
    task["done"] = "yes" if done else ""
    for offer in data["offers"]:
        if task in _offer_tasks(data, offer):
            set_applied(data, offer["id"], done)
    for contact in data["contacts"]:
        if task in _contact_tasks(data, contact):
            set_contacted(data, contact["id"], done)
    return task


def add_drafts(data, drafts, todo):
    today = date.today().isoformat()
    for d in drafts:
        d.update({"id": uuid.uuid4().hex[:8], "date": today, "critic_rounds": len(d["rounds"])})
        data["drafts"].append(d)
    data["todo"].extend(todo)


def to_excel(data):
    """The tracker as a formatted .xlsx file (bytes): one tab per list, colored statuses, clickable links."""
    wb = Workbook()
    wb.remove(wb.active)
    for title, key, cols in SHEETS:
        ws = wb.create_sheet(title)
        ws.append([h for h, _, _ in cols])
        for i, (_, _, width) in enumerate(cols, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = width
            cell = ws.cell(1, i)
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=GREEN)
            cell.alignment = Alignment(vertical="center")
        for row in data[key]:
            ws.append([row.get(k, "") for _, k, _ in cols])
            r = ws.max_row
            for i, (header, k, _) in enumerate(cols, start=1):
                cell = ws.cell(r, i)
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                value = str(row.get(k, ""))
                if value.startswith(("http", "mailto")):
                    cell.value, cell.hyperlink, cell.font = "Open", value, Font(color=GREEN, underline="single")
                elif header in ("Status", "Done") and value:
                    done = value.startswith(("Applied", "Contacted", "approved", "yes"))
                    cell.font = Font(bold=True, color=GREEN if done else (GOLD if value != "rejected" else "A33B2B"))
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        ws.row_dimensions[1].height = 22
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
