#!/usr/bin/env python3
"""Load the knowledge base into Cosmos DB with embeddings (the "R" in RAG).

Reads data/knowledge-base.json, splits long documents into chunks, embeds each chunk with
Azure OpenAI, and upserts it into the Cosmos DB "kb" container. Chunks of documents that were
removed from the file are deleted, so the container always matches the file.

Uses your `az login` identity (the ARM template grants it the needed roles via deployerPrincipalId).

Usage:
  python3 ingest.py --cosmos-endpoint https://<account>.documents.azure.com:443/ \
                    --openai-endpoint https://<name>.openai.azure.com/
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone

MAX_CHUNK_CHARS = 1000


def chunk_text(text, limit=MAX_CHUNK_CHARS):
    """Split text into chunks of at most `limit` characters on paragraph, then sentence, boundaries."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    pieces = []
    for para in re.split(r"\n\s*\n", text):
        pieces.extend(re.split(r"(?<=[.!?])\s+", para.strip()) if len(para) > limit else [para.strip()])
    chunks, current = [], ""
    for piece in filter(None, pieces):
        while len(piece) > limit:  # a single very long sentence
            chunks.append(piece[:limit]); piece = piece[limit:]
        if current and len(current) + 1 + len(piece) > limit:
            chunks.append(current); current = piece
        else:
            current = f"{current} {piece}".strip()
    if current:
        chunks.append(current)
    return chunks


def build_chunks(docs):
    out = []
    for doc in docs:
        for n, text in enumerate(chunk_text(doc["content"]), start=1):
            out.append({"id": f"{doc['id']}-c{n}", "docId": doc["id"], "title": doc["title"],
                        "category": doc.get("category", ""), "content": text})
    return out


def with_retry(action, what, attempts=10, wait=30):
    """Role assignments can take a few minutes to apply after a deployment; retry 401/403."""
    for i in range(1, attempts + 1):
        try:
            return action()
        except Exception as exc:  # noqa: BLE001
            code = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
            if code in (401, 403) and i < attempts:
                print(f"  {what}: access not active yet ({code}); retrying in {wait}s ({i}/{attempts})")
                time.sleep(wait)
                continue
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cosmos-endpoint", required=True)
    p.add_argument("--openai-endpoint", required=True)
    p.add_argument("--database", default="appdb")
    p.add_argument("--container", default="kb")
    p.add_argument("--embedding-deployment", default="embedding")
    p.add_argument("--file", default="data/knowledge-base.json")
    args = p.parse_args()

    from azure.cosmos import CosmosClient
    from azure.identity import AzureCliCredential, get_bearer_token_provider
    from openai import AzureOpenAI

    docs = json.load(open(args.file, encoding="utf-8"))
    chunks = build_chunks(docs)
    print(f"{len(docs)} documents -> {len(chunks)} chunks")

    cred = AzureCliCredential()
    oai = AzureOpenAI(azure_endpoint=args.openai_endpoint, api_version="2025-04-01-preview",
                      azure_ad_token_provider=get_bearer_token_provider(cred, "https://cognitiveservices.azure.com/.default"))
    container = CosmosClient(args.cosmos_endpoint, credential=cred) \
        .get_database_client(args.database).get_container_client(args.container)

    texts = [f"{c['title']}\n{c['content']}" for c in chunks]
    vectors = []
    for i in range(0, len(texts), 16):
        batch = texts[i:i + 16]
        resp = with_retry(lambda: oai.embeddings.create(model=args.embedding_deployment, input=batch), "Azure OpenAI")
        vectors.extend(d.embedding for d in resp.data)
    print(f"Embedded {len(vectors)} chunks ({len(vectors[0])} dimensions)")

    now = datetime.now(timezone.utc).isoformat()
    for chunk, vector in zip(chunks, vectors):
        item = {**chunk, "embedding": vector, "updatedAt": now}
        with_retry(lambda: container.upsert_item(item), "Cosmos DB")
    print(f"Upserted {len(chunks)} chunks into {args.database}/{args.container}")

    keep = {c["id"] for c in chunks}
    existing = list(container.query_items("SELECT c.id FROM c", enable_cross_partition_query=True))
    stale = [e["id"] for e in existing if e["id"] not in keep]
    for item_id in stale:
        container.delete_item(item_id, partition_key=item_id)
    print(f"Removed {len(stale)} stale chunks. Knowledge base is up to date.")


if __name__ == "__main__":
    sys.exit(main())
