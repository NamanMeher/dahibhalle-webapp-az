"""Fakes for Azure OpenAI and Cosmos DB so tests run offline (locally and in GitHub Actions)."""
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "function"), str(ROOT)]
os.environ.update(APIM_SHARED_SECRET="test-secret", COSMOS_ENDPOINT="https://fake-cosmos",
                  AZURE_OPENAI_ENDPOINT="https://fake-openai", COSMOS_DATABASE="appdb", COSMOS_CONTAINER="contacts")

import ingest  # noqa: E402
import rag  # noqa: E402


def fake_vector(text):
    """Deterministic bag-of-words embedding: texts sharing words score as similar."""
    v = [0.0] * 256
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) > 2:
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 256] += 1
    n = math.sqrt(sum(x * x for x in v)) or 1
    return [x / n for x in v]


class FakeOpenAI:
    def __init__(self):
        self.chat_calls = []
        self.reply = "Our offices are in Pune and Bengaluru [1]."
        outer = self

        class Embeddings:
            def create(self, model, input):
                return type("R", (), {"data": [type("D", (), {"embedding": fake_vector(t)}) for t in input]})

        class Completions:
            def create(self, **kw):
                outer.chat_calls.append(kw)
                msg = type("M", (), {"content": outer.reply})
                return type("R", (), {"choices": [type("C", (), {"message": msg})]})

        self.embeddings = Embeddings()
        self.chat = type("Chat", (), {"completions": Completions()})()


class FakeKbContainer:
    def __init__(self):
        docs = json.load(open(ROOT / "data" / "knowledge-base.json", encoding="utf-8"))
        self.items = [{**c, "embedding": fake_vector(f"{c['title']}\n{c['content']}")} for c in ingest.build_chunks(docs)]

    def query_items(self, query, parameters, enable_cross_partition_query):
        k = int(re.search(r"TOP (\d+)", query).group(1))
        v = parameters[0]["value"]
        scored = [{**{f: i[f] for f in ("id", "docId", "title", "category", "content")},
                   "score": sum(a * b for a, b in zip(v, i["embedding"]))} for i in self.items]
        return sorted(scored, key=lambda s: -s["score"])[:k]


@pytest.fixture
def fake_ai(monkeypatch):
    ai, kb = FakeOpenAI(), FakeKbContainer()
    monkeypatch.setattr(rag, "_openai", lambda: ai)
    monkeypatch.setattr(rag, "_kb_container", lambda: kb)
    return ai
