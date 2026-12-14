#!/usr/bin/env bash
# One-command deployment: contact form (v1) + "Ask Acme" RAG assistant (v2) + draft replies (v3).
# Safe to rerun: it updates the same resources. GitHub Actions runs this on every merge to main
# (.github/workflows/deploy.yml); you can also run it by hand after `az login`.
#
# Optional environment variables (set by the GitHub workflow):
#   DEPLOYER_PRINCIPAL_ID  object ID of the identity running this script (default: the signed-in user)
#   VIEWER_PRINCIPAL_ID    object ID of a person who gets read-only access to Cosmos DB data
#   OPENAI_LOCATION        region for Azure OpenAI if <region> lacks Global Standard models (e.g. southindia)
#
# Usage: ./deploy.sh <resource-group> <region> <publisher-email> [name-prefix] [custom-domain-origin] [extra-origins-json]
# Example: ./deploy.sh rg-contact-form eastus you@example.com form https://www.example.com '["https://example.com"]'
set -euo pipefail

RG="${1:?resource group required}"
LOC="${2:?region required (e.g. eastus)}"
EMAIL="${3:?publisher email required}"
PREFIX="${4:-form}"
ORIGIN="${5:-}"
CUSTOM_ORIGINS="${6:-[]}"
cd "$(dirname "$0")"

echo "1/7 Resource group $RG in $LOC"
az group create -n "$RG" -l "$LOC" -o none

echo "2/7 Azure resources (first run ~10 min; Cosmos vector search can take up to 15 min to switch on)"
ME="${DEPLOYER_PRINCIPAL_ID:-$(az ad signed-in-user show --query id -o tsv 2>/dev/null || echo "")}"
VIEWER="${VIEWER_PRINCIPAL_ID:-}"
deploy() {
  az deployment group create -g "$RG" -n main --template-file infra/azuredeploy.json \
    --parameters namePrefix="$PREFIX" publisherEmail="$EMAIL" deployerPrincipalId="$ME" viewerPrincipalId="$VIEWER" customDomainOrigin="$ORIGIN" websiteCustomOrigins="$CUSTOM_ORIGINS" \
    ${OPENAI_LOCATION:+"openAiLocation=$OPENAI_LOCATION"} -o none
}
if ! deploy; then
  echo "   Deployment failed. If the error mentions vector search or vectorEmbeddingPolicy, Cosmos DB is still"
  echo "   switching the feature on. Waiting 10 minutes, then retrying once..."
  sleep 600
  deploy
fi

out() { az deployment group show -g "$RG" -n main --query "properties.outputs.$1.value" -o tsv; }
WEBST=$(out webStorageName); FUNC=$(out functionAppName); SITE=$(out websiteUrl)
API=$(out apiEndpoint); ASK=$(out askEndpoint); KEY=$(out websiteApiKey)
COSMOS=$(out cosmosEndpoint); OAI=$(out openAiEndpoint)

echo "3/7 Function code (ask + submit)"
rm -f function.zip
(cd function && zip -qr ../function.zip . -x '__pycache__/*' 'local.settings.json')
az functionapp deployment source config-zip -g "$RG" -n "$FUNC" --src function.zip --build-remote true -o none

echo "4/7 Knowledge base: embed data/knowledge-base.json into Cosmos DB"
python3 -m pip install -q --user -r requirements-tools.txt 2>/dev/null || python3 -m pip install -q -r requirements-tools.txt
python3 ingest.py --cosmos-endpoint "$COSMOS" --openai-endpoint "$OAI"

echo "5/7 Static website hosting"
az storage blob service-properties update --account-name "$WEBST" --auth-mode key \
  --static-website --index-document index.html --404-document index.html -o none

echo "6/7 Website files"
# Build a copy so the committed web/config.js stays a placeholder.
rm -rf .build && mkdir -p .build && cp -r web .build/web
printf 'window.APP_CONFIG = { apiUrl: "%s", askUrl: "%s", apiKey: "%s" };\n' "$API" "$ASK" "$KEY" > .build/web/config.js
az storage blob upload-batch --account-name "$WEBST" --auth-mode key -d '$web' -s .build/web --overwrite -o none

echo "7/7 Done"
echo "   Website (storage address): $SITE"
[ -n "$ORIGIN" ] && echo "   Website (custom domain):   $ORIGIN  -> purge your CDN cache so the new page shows"
echo "   Test the assistant:        python3 eval.py --ask-url $ASK --key $KEY"
