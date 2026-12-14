import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone

import azure.functions as func

# Anonymous at the Functions level: only API Management knows APIM_SHARED_SECRET
# (set by the ARM template) and adds it as the x-apim-secret header.
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)

LIMITS = {"name": 100, "email": 254, "city": 100, "message": 2000}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _json(body: dict, status: int) -> func.HttpResponse:
    return func.HttpResponse(json.dumps(body), status_code=status, mimetype="application/json")


@app.route(route="submit", methods=["POST"])
@app.cosmos_db_output(
    arg_name="doc",
    database_name="%COSMOS_DATABASE%",
    container_name="%COSMOS_CONTAINER%",
    connection="COSMOS",
)
def submit(req: func.HttpRequest, doc: func.Out[func.Document]) -> func.HttpResponse:
    expected = os.environ.get("APIM_SHARED_SECRET", "")
    supplied = req.headers.get("x-apim-secret", "")
    if not expected or not hmac.compare_digest(expected, supplied):
        return _json({"error": "forbidden"}, 403)

    try:
        body = req.get_json()
        if not isinstance(body, dict):
            raise ValueError
    except ValueError:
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

    item = {
        "id": str(uuid.uuid4()),
        **data,
        "email": data["email"].lower(),
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }
    doc.set(func.Document.from_dict(item))
    logging.info("Saved contact %s", item["id"])
    return _json({"id": item["id"], "status": "saved"}, 201)
