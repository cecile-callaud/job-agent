import io, json, os
from datetime import date
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from pypdf import PdfReader
import store
from drafts import DEFAULT_RULES, todo_for_draft
from pipeline import run_agent
from chat import chat

if os.environ.get("MOCK"):        # free test mode: no LinkedIn, no Gemini, no Tomba
    import mock
    mock.install()

app = FastAPI()


class RunRequest(BaseModel):
    user: str
    criteria: dict


class ChatRequest(BaseModel):
    user: str
    message: str
    history: list = []


class DraftUpdate(BaseModel):
    status: str          # "approved" or "rejected"
    subject: str = ""
    message: str = ""


@app.get("/")
def home():
    return FileResponse("static/index.html")


@app.get("/demo")
def demo():
    """Ready-made profile for graders: a fictional candidate."""
    return {
        "cv": open("demo_cv.txt").read(),
        "criteria": {
            "location": "New York", "titles": ["senior data scientist", "data scientist"],
            "sectors": ["tech", "software", "e-commerce"], "work_types": ["onsite", "hybrid", "remote"],
            "years": 4, "min_salary": 160000, "hours": 168, "languages": ["Spanish"],
            "exclude_companies": [], "exclude_sectors": ["staffing", "recruiting", "defense"],
            "needs_sponsorship": False, "premium": False, "rules": DEFAULT_RULES, "style": "",
        },
        "mock": bool(os.environ.get("MOCK")),
    }


@app.post("/cv")
async def read_cv(file: UploadFile):
    reader = PdfReader(io.BytesIO(await file.read()))
    return {"text": "\n".join(page.extract_text() or "" for page in reader.pages)}


@app.post("/run")
async def run(req: RunRequest):
    async def events():
        try:
            async for event in run_agent(req.user.strip(), req.criteria):
                yield json.dumps(event, default=str) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "text": str(e)}) + "\n"
    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/chat")
async def chat_endpoint(req: ChatRequest):
    try:
        result = await chat(req.user.strip(), req.message, req.history)
        return result | {"tracker": tracker_view(store.load(req.user.strip()))}
    except Exception as e:
        return {"reply": f"Sorry, something went wrong: {e}", "drafts": [], "tracker": None}


tracker_view = store.view


@app.get("/tracker/{user}")
def tracker(user: str):
    return tracker_view(store.load(user))


@app.post("/offers/{user}/{offer_id}/applied")
def applied(user: str, offer_id: str, value: bool = True):
    data = store.load(user)
    if not any(o["id"] == offer_id for o in data["offers"]):
        raise HTTPException(404, "This offer belongs to another name: check the name at the top of your profile.")
    store.set_applied(data, offer_id, value)
    store.save(user, data)
    return tracker_view(data)


@app.post("/contacts/{user}/{contact_id}/contacted")
def contacted(user: str, contact_id: str, value: bool = True):
    data = store.load(user)
    if not any(c["id"] == contact_id for c in data["contacts"]):
        raise HTTPException(404, "This contact belongs to another name: check the name at the top of your profile.")
    store.set_contacted(data, contact_id, value)
    store.save(user, data)
    return tracker_view(data)


@app.post("/drafts/{user}/{draft_id}")
def update_draft(user: str, draft_id: str, update: DraftUpdate):
    """Human-in-the-loop: nothing goes to the to-do until the user approves it."""
    data = store.load(user)
    draft = next((d for d in data["drafts"] if d["id"] == draft_id), None)
    if not draft:
        raise HTTPException(404, "This message belongs to another name: check the name at the top of your profile.")
    draft["status"] = update.status
    if update.status == "approved":
        draft["message"], draft["subject"] = update.message or draft["message"], update.subject or draft["subject"]
        data["todo"].append(todo_for_draft(draft))
    store.save(user, data)
    return {"draft": draft, "tracker": tracker_view(data)}


@app.post("/todo/{user}/{index}")
def toggle_todo(user: str, index: int):
    data = store.load(user)
    store.toggle_todo(data, index)
    store.save(user, data)
    return tracker_view(data)


@app.get("/tracker/{user}/xlsx")
def download(user: str):
    return Response(store.to_excel(store.load(user)),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="job-tracker-{date.today()}.xlsx"',
                             "Cache-Control": "no-store"})
