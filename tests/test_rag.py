import json

import azure.functions as func
import pytest

import function_app
import ingest
import rag

FUNCS = {f.get_function_name(): f.get_user_function() for f in function_app.app.get_functions()}


class Out:
    value = None

    def set(self, v):
        self.value = v


def call(route, body=None, secret="test-secret", raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    req = func.HttpRequest("POST", f"/api/{route}", headers={"x-apim-secret": secret}, body=data)
    if route == "submit":
        out = Out()
        resp = FUNCS[route](req, out)
        return resp.status_code, json.loads(resp.get_body()), (dict(out.value) if out.value else None)
    resp = FUNCS[route](req)
    return resp.status_code, json.loads(resp.get_body())


GOOD = {"name": "Asha Rao", "email": "Asha@Example.com", "city": "Pune",
        "message": "What do the Managed Azure pricing plans Starter and Growth cost per month?"}


# ---------- knowledge base / ingestion ----------
def test_knowledge_base_is_valid():
    docs = json.load(open("data/knowledge-base.json", encoding="utf-8"))
    ids = [d["id"] for d in docs]
    assert len(ids) == len(set(ids))
    assert all(d["title"] and d["content"] for d in docs)


def test_chunking_respects_limit():
    long_text = " ".join(f"Sentence number {i} has some words." for i in range(200))
    chunks = ingest.chunk_text(long_text)
    assert len(chunks) > 1 and all(len(c) <= ingest.MAX_CHUNK_CHARS for c in chunks)
    assert ingest.chunk_text("   ") == []


# ---------- RAG ----------
def test_answer_is_grounded_with_sources(fake_ai):
    r = rag.answer("Where are your office locations?")
    assert r["grounded"] and r["sources"] and r["sources"][0]["n"] == 1
    assert fake_ai.chat_calls[-1]["messages"][0]["role"] == "system"


def test_no_match_skips_the_model(fake_ai):
    r = rag.answer("zzqx blorp")
    assert r == {"answer": rag.NO_ANSWER, "sources": [], "grounded": False}
    assert fake_ai.chat_calls == []


def test_model_refusal_is_not_grounded(fake_ai):
    fake_ai.reply = rag.NO_ANSWER
    r = rag.answer("Where are your offices located")
    assert not r["grounded"] and r["sources"] == []


def test_draft_reply_uses_first_name_only(fake_ai):
    fake_ai.reply = "Hi Asha,\nThe Growth plan is INR 60,000 per month [1].\nBest regards,\nAcme Cloud Co. team"
    d = rag.draft_reply("Asha Rao", "Pune", GOOD["message"])
    assert d["sources"] and "Sender first name: Asha\n" in fake_ai.chat_calls[-1]["messages"][1]["content"]
    assert "Rao" not in fake_ai.chat_calls[-1]["messages"][1]["content"]


# ---------- /api/ask ----------
def test_ask_ok(fake_ai):
    fake_ai.reply = "Starter costs INR 25,000 per month [1]."
    status, body = call("ask", {"question": "How much is the Starter plan?"})
    assert status == 200 and body["grounded"]


@pytest.mark.parametrize("body,raw,secret,expected", [
    ({"question": "hi"}, None, "test-secret", 400),
    (None, b"not json", "test-secret", 400),
    ({"question": "Where are your offices?"}, None, "wrong", 403),
])
def test_ask_rejects_bad_requests(fake_ai, body, raw, secret, expected):
    assert call("ask", body, secret=secret, raw=raw)[0] == expected


def test_ask_returns_502_when_ai_fails(monkeypatch):
    monkeypatch.setattr(rag, "answer", lambda q: (_ for _ in ()).throw(RuntimeError("down")))
    assert call("ask", {"question": "Where are your offices?"})[0] == 502


# ---------- /api/submit ----------
def test_submit_saves_draft_reply(fake_ai):
    fake_ai.reply = "Hi Asha,\nGrowth is INR 60,000 per month [1].\nBest regards,\nAcme Cloud Co. team"
    status, _, doc = call("submit", GOOD)
    assert status == 201 and doc["email"] == "asha@example.com" and doc["status"] == "new"
    assert doc["draftReply"]["sources"][0]["id"] == "kb-07"


def test_submit_still_saves_when_ai_fails(monkeypatch):
    monkeypatch.setattr(rag, "draft_reply", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    status, _, doc = call("submit", GOOD)
    assert status == 201 and doc["draftReply"] is None


def test_submit_validation_and_honeypot(fake_ai):
    assert call("submit", {**GOOD, "city": ""})[:2] == (400, {"errors": ["City is required."]})
    assert call("submit", {**GOOD, "email": "bad"})[0] == 400
    status, _, doc = call("submit", {**GOOD, "website": "spam"})
    assert status == 201 and doc is None
