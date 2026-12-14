import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone

import azure.functions as func

import rag

# Anonymous at the Functions level: only API Management knows APIM_SHARED_SECRET
# (set by the ARM template) and adds it as the x-apim-secret header.
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

LIMITS = {"name": 100, "email": 254, "city": 100, "message": 2000}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
QUESTION_MIN, QUESTION_MAX = 3, 500


def _json(body: dict, status: int) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json")


def _from_apim(req: func.HttpRequest) -> bool:
    expected = os.environ.get("APIM_SHARED_SECRET", "")
    return bool(expected) and hmac.compare_digest(expected, req.headers.get("x-apim-secret", ""))


def _body(req: func.HttpRequest):
    try:
        body = req.get_json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


@app.route(route="ask", methods=["POST"])
def ask(req: func.HttpRequest) -> func.HttpResponse:
    """v2: answer a visitor question from the knowledge base (RAG)."""
    if not _from_apim(req):
        return _json({"error": "forbidden"}, 403)
    body = _body(req)
    if body is None:
        return _json({"errors": ["Request body must be a JSON object."]}, 400)

    question = " ".join(str(body.get("question", "")).split())
    if not (QUESTION_MIN <= len(question) <= QUESTION_MAX):
        return _json({"errors": [f"Question must be {QUESTION_MIN}-{QUESTION_MAX} characters."]}, 400)

    try:
        result = rag.answer(question)
    except Exception:
        logging.exception("RAG answer failed")
        return _json({"error": "The assistant is unavailable right now. Please use the contact form."}, 502)
    logging.info("ask grounded=%s sources=%s", result["grounded"], [s["id"] for s in result["sources"]])
    return _json(result, 200)


@app.route(route="submit", methods=["POST"])
@app.cosmos_db_output(
    arg_name="doc",
    database_name="%COSMOS_DATABASE%",
    container_name="%COSMOS_CONTAINER%",
    connection="COSMOS",
)
def submit(req: func.HttpRequest, doc: func.Out[func.Document]) -> func.HttpResponse:
    """v1 contact form + v3: a draft reply for staff, generated from the knowledge base."""
    if not _from_apim(req):
        return _json({"error": "forbidden"}, 403)
    body = _body(req)
    if body is None:
        return _json({"errors": ["Request body must be a JSON object."]}, 400)

    # Honeypot: real users never see or fill the "website" field; bots often do.
    if str(body.get("website", "")).strip():
        logging.info("Honeypot triggered; submission discarded")
        return _json({"id": str(uuid.uuid4()), "status": "saved"}, 201)

    data = {k: str(body.get(k, "")).strip() for k in LIMITS}
    errors = []
    for field in ("name", "email", "city", "message"):
        if not data[field]:
            errors.append(f"{field.capitalize()} is required.")
        elif len(data[field]) > LIMITS[field]:
            errors.append(f"{field.capitalize()} must be at most {LIMITS[field]} characters.")
    if data["email"] and len(data["email"]) <= LIMITS["email"] and not EMAIL_RE.match(data["email"]):
        errors.append("Email address is not valid.")
    if errors:
        return _json({"errors": errors}, 400)

    now = datetime.now(timezone.utc).isoformat()
    item = {"id": str(uuid.uuid4()), **data, "email": data["email"].lower(), "createdAt": now, "status": "new"}

    # v3: draft a reply for staff. The submission is saved even if this fails.
    try:
        draft = rag.draft_reply(data["name"], data["city"], data["message"])
        item["draftReply"] = {**draft, "createdAt": now}
    except Exception:
        logging.exception("Draft reply failed; saving submission without it")
        item["draftReply"] = None

    doc.set(func.Document.from_dict(item))
    logging.info("Saved contact %s (draft=%s)", item["id"], item["draftReply"] is not None)
    return _json({"id": item["id"], "status": "saved"}, 201)
