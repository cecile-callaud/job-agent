"""The tracker: one JSON per user (memory across sessions), exported to Excel on demand.
Locally it is saved in ./data/. On Cloud Run, set BUCKET to save it in Cloud Storage."""
import io, json, os, re
from datetime import date
from openpyxl import Workbook

BUCKET = os.environ.get("BUCKET")
EMPTY = {"seen": {}, "formats": {}, "offers": [], "contacts": [], "posts": [], "drafts": [], "todo": []}
COLUMNS = {
    "offers": ["date", "score", "title", "company", "location", "posted", "url", "details", "reason", "below_threshold"],
    "contacts": ["date", "company", "job", "name", "role", "kind", "linkedin_search", "email", "email_status", "why"],
    "posts": ["date", "company", "job", "posts_search"],
    "drafts": ["date", "company", "job", "contact", "type", "subject", "message", "critic_rounds", "approved_by_critic", "status"],
    "todo": ["date", "task", "link", "done"],
}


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
    return data


def save(user, data):
    text = json.dumps(data, indent=1)
    if BUCKET:
        from google.cloud import storage
        storage.Client().bucket(BUCKET).blob(_path(user)).upload_from_string(text, "application/json")
    else:
        os.makedirs("data", exist_ok=True)
        open(os.path.join("data", _path(user)), "w").write(text)


def add_offers(data, favorites, below, scored):
    today = date.today().isoformat()
    for j in favorites:
        data["offers"].append({
            "date": today, "score": j["score"], "title": j["title"], "company": j["company"],
            "location": j["location"], "posted": j["posted"][:10], "url": j["url"],
            "details": ", ".join(f"{k} {v}" for k, v in j["details"].items()),
            "reason": j["reason"], "below_threshold": "yes" if below else "",
        })
    # every scored offer is remembered, so the next run never scores it again
    for j in scored:
        data["seen"][j["id"]] = today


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
        data["contacts"].append({"date": today, "company": job["company"], "job": job["title"], **c})
    data["posts"].append({"date": today, "company": job["company"], "job": job["title"],
                          "posts_search": research["posts_search"]})


def add_drafts(data, drafts, todo):
    today = date.today().isoformat()
    for d in drafts:
        data["drafts"].append({"date": today, **{k: v for k, v in d.items() if k != "rounds"},
                               "critic_rounds": len(d["rounds"])})
    data["todo"].extend(todo)


def to_excel(data):
    """The tracker as an .xlsx file (bytes), one tab per list."""
    wb = Workbook()
    wb.remove(wb.active)
    for tab, cols in COLUMNS.items():
        ws = wb.create_sheet(tab.capitalize())
        ws.append(cols)
        for row in data[tab]:
            ws.append([row.get(c, "") for c in cols])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
