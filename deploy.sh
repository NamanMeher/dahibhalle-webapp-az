#!/usr/bin/env bash
# One-command deployment of the serverless contact form.
# Run in Azure Cloud Shell (Bash) or any shell with Azure CLI + zip, after `az login`.
#
# Usage: ./deploy.sh <resource-group> <region> <publisher-email> [name-prefix]
# Example: ./deploy.sh rg-contact-form eastus you@example.com form
set -euo pipefail

RG="${1:?resource group required}"
LOC="${2:?region required (e.g. eastus)}"
EMAIL="${3:?publisher email required}"
PREFIX="${4:-form}"
cd "$(dirname "$0")"

echo "1/5 Resource group $RG in $LOC"
az group create -n "$RG" -l "$LOC" -o none

echo "2/5 Azure resources (API Management can take several minutes)"
ME=$(az ad signed-in-user show --query id -o tsv 2>/dev/null || echo "")
az deployment group create -g "$RG" -n main --template-file infra/azuredeploy.json \
  --parameters namePrefix="$PREFIX" publisherEmail="$EMAIL" dataViewerPrincipalId="$ME" -o none

out() { az deployment group show -g "$RG" -n main --query "properties.outputs.$1.value" -o tsv; }
WEBST=$(out webStorageName); FUNC=$(out functionAppName)
API=$(out apiEndpoint); KEY=$(out websiteApiKey); SITE=$(out websiteUrl)

echo "3/5 Function code"
rm -f function.zip
(cd function && zip -qr ../function.zip . -x '__pycache__/*' 'local.settings.json')
az functionapp deployment source config-zip -g "$RG" -n "$FUNC" --src function.zip --build-remote true -o none

echo "4/5 Static website hosting"
az storage blob service-properties update --account-name "$WEBST" --auth-mode key \
  --static-website --index-document index.html --404-document index.html -o none

echo "5/5 Website files"
printf 'window.APP_CONFIG = { apiUrl: "%s", apiKey: "%s" };\n' "$API" "$KEY" > web/config.js
az storage blob upload-batch --account-name "$WEBST" --auth-mode key \
  -d '$web' -s web --overwrite -o none

echo
echo "Done. Open your form: $SITE"
