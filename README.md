# Acme Cloud Co. website: contact form + "Ask Acme" RAG assistant (v2/v3 POC)

```
Browser ─> Blob static website (index.html: Ask box + contact form)
        ─> API Management (Consumption): CORS, rate limit, subscription key
        ─> Azure Functions (Python, Flex Consumption)
             /api/ask    v2: question -> embedding -> Cosmos DB vector search -> Azure OpenAI answer with sources
             /api/submit v1: save the contact form; v3: also save an AI draft reply for staff
        ─> Cosmos DB (serverless): "contacts" (form data) + "kb" (knowledge base with vectors)
        ─> Azure OpenAI: "embedding" (text-embedding-3-small) + "chat" (gpt-5-mini)
```
All data in `data/knowledge-base.json` is fictional dummy data.

## How changes reach Azure (GitHub first)

```
feature branch ──push──> Pull request ──CI──> tests + Azure what-if (when configured)
                                    │
                                 merge
                                    ▼
                    main ──Deploy workflow──> deploy.sh -> CDN purge -> eval.py (needs 12/13)
```
GitHub is the source of truth: nobody deploys from a laptop once this is set up.

| Path | Purpose |
|---|---|
| `.github/workflows/ci.yml` | On every pull request: unit tests and JSON/script checks, plus an Azure what-if summary when OIDC is configured |
| `.github/workflows/deploy.yml` | On merge to `main`: deploy, purge CDN (optional), score the assistant |
| `scripts/setup-github-oidc.sh` | One-time: deployment identity + GitHub secrets/variables, no passwords stored |
| `tests/` | Offline tests with fake Azure OpenAI and Cosmos DB (`pytest -q tests`) |
| `deploy.sh` | Deploys resources, function code, knowledge base and website (run by the workflow) |
| `infra/azuredeploy.json` | ARM template (v1 resources + Azure OpenAI, vector-enabled `kb` container, `/ask` API) |
| `function/function_app.py`, `function/rag.py` | HTTP functions `ask` and `submit`; retrieval and prompts |
| `data/knowledge-base.json` | 16 dummy help articles: the assistant's only knowledge |
| `ingest.py` | Embeds the knowledge base into Cosmos DB (run by deploy.sh) |
| `data/eval-questions.json`, `eval.py` | 13 test questions and the scorer |
| `web/index.html`, `web/config.js` | The page; `config.js` stays a placeholder in Git, deploy.sh writes the real one at deploy time |

## One-time setup

```bash
az login
gh auth login
bash scripts/setup-github-oidc.sh <resource-group> <region> <owner/repo> <your-email> <name-prefix> [https://your-custom-domain]
```
Use the **same resource group and name prefix as v1** so the upgrade happens in place.
The Azure what-if preview needs the `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, and `AZURE_SUBSCRIPTION_ID` Actions secrets
set up by the script. CI reports the preview as skipped if none are available (including on fork pull requests),
and fails with a configuration error if only some are available. The preview does not change Azure resources.

Optional: add `CDN_TYPE` (`afd` or `cdn`), `CDN_PROFILE`, `CDN_ENDPOINT` (and `CDN_RESOURCE_GROUP`) as repository
variables so each deploy purges the CDN. Optional: add required reviewers to the `production` environment to approve each deploy.

If the site answers on more than one custom origin (e.g. apex and www), set `CUSTOM_DOMAIN_ORIGIN` to the main one and
add the rest as a JSON array in the `WEBSITE_CUSTOM_ORIGINS` repository variable so CORS allows them all. For example:
`CUSTOM_DOMAIN_ORIGIN=https://www.dahibhalle.com` and `WEBSITE_CUSTOM_ORIGINS=["https://dahibhalle.com"]`.
Manual deploys take the same array as the sixth argument of `deploy.sh`.

If your region has no Global Standard deployments of the chat and embedding models (e.g. `centralindia`), set the
`OPENAI_LOCATION` repository variable (or environment variable for manual deploys) to a region that does, e.g. `southindia`.
Only the Azure OpenAI account goes there; everything else stays in the resource group's region.

## Day-to-day

1. Create a branch, change code or `data/knowledge-base.json`, push, open a pull request.
2. Read the CI summary: tests, then the list of proposed Azure changes if the preview ran. A `Delete` is flagged **WARNING**.
3. Merge. The Deploy workflow runs and fails if the assistant scores below 12 of 13.

Manual deploy is still possible (`./deploy.sh <rg> <region> <email> <prefix> [domain] [extra-origins-json]` after `az login`), but avoid it once GitHub is set up.

## Change what the assistant knows

Edit `data/knowledge-base.json` (and add matching questions to `data/eval-questions.json`) in a pull request.
Merging it re-runs ingestion automatically. Chunks of removed documents are deleted.

## See the v3 draft replies

Cosmos DB > Data Explorer > `appdb` > `contacts`. Each new item has `draftReply.text` and `draftReply.sources`.
Drafts are for staff only; visitors never see them.

## Settings you may tune (Function App > Environment variables)

| Setting | Default | Effect |
|---|---|---|
| `RAG_TOP_K` | 4 | Chunks sent to the model per question |
| `RAG_MIN_SCORE` | 0.25 | Minimum similarity; below it the assistant says "I don't know" without calling the model |
| `RAG_REASONING_EFFORT` | low | Model reasoning effort (low = faster, cheaper) |

## Notes

- Models: `gpt-5-mini` 2025-08-07 and `text-embedding-3-small` 1. Change with the `chatModelName`/`chatModelVersion`
  template parameters if your region lacks them or they near retirement.
- No keys: the function uses a managed identity for Cosmos DB and Azure OpenAI; `ingest.py` uses your `az login`.
- Vector search is switched on for the Cosmos account by the template. It can take up to 15 minutes; `deploy.sh` retries once.
- Remove everything: `az group delete -n <resource-group> --yes`
