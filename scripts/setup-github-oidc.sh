#!/usr/bin/env bash
# ONE-TIME setup: lets GitHub Actions deploy to Azure without storing any password.
# Creates a managed identity in your resource group, trusts your GitHub repo (OpenID Connect),
# gives it rights on the resource group only, and saves the settings as GitHub secrets/variables.
#
# Needs: az login (Owner on the resource group or subscription), and GitHub CLI `gh auth login`
# (repo admin). Without gh, it prints the values to add by hand.
#
# Usage: bash scripts/setup-github-oidc.sh <resource-group> <region> <owner/repo> <email> <name-prefix> [https://custom-domain]
set -euo pipefail
RG="${1:?resource group}"; REGION="${2:?region}"; REPO="${3:?owner/repo}"
EMAIL="${4:?publisher email}"; PREFIX="${5:?name prefix}"; ORIGIN="${6:-}"

SUB=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
ID_NAME="id-github-deploy-${PREFIX}"

echo "1/4 Resource group and deployment identity"
az group create -n "$RG" -l "$REGION" -o none
az identity create -g "$RG" -n "$ID_NAME" -o none
CLIENT_ID=$(az identity show -g "$RG" -n "$ID_NAME" --query clientId -o tsv)
PRINCIPAL_ID=$(az identity show -g "$RG" -n "$ID_NAME" --query principalId -o tsv)

echo "2/4 Trust GitHub: deploys from the 'production' environment, previews from pull requests"
PAIRS=("github-production:repo:${REPO}:environment:production" "github-pull-requests:repo:${REPO}:pull_request")
# GitHub may send subjects with immutable IDs (repo:owner@ownerId/name@repoId:...); trust that form too.
REPO_IDS=$(gh api "repos/$REPO" --jq '"\(.owner.login)@\(.owner.id)/\(.name)@\(.id)"' 2>/dev/null || echo "")
if [ -n "$REPO_IDS" ]; then
  PAIRS+=("github-production-ids:repo:${REPO_IDS}:environment:production" "github-pull-requests-ids:repo:${REPO_IDS}:pull_request")
fi
for pair in "${PAIRS[@]}"; do
  name="${pair%%:*}"; subject="${pair#*:}"
  az identity federated-credential create -g "$RG" --identity-name "$ID_NAME" -n "$name" \
    --issuer https://token.actions.githubusercontent.com --subject "$subject" \
    --audiences api://AzureADTokenExchange -o none 2>/dev/null || echo "   $name already exists"
done

echo "3/4 Permissions on $RG only (Contributor + Role Based Access Control Administrator)"
RG_ID=$(az group show -n "$RG" --query id -o tsv)
for role in "Contributor" "Role Based Access Control Administrator"; do
  az role assignment create --assignee-object-id "$PRINCIPAL_ID" --assignee-principal-type ServicePrincipal \
    --role "$role" --scope "$RG_ID" -o none 2>/dev/null || echo "   '$role' already assigned"
done
ME=$(az ad signed-in-user show --query id -o tsv 2>/dev/null || echo "")

echo "4/4 GitHub secrets and variables for $REPO"
declare -A SECRETS=([AZURE_CLIENT_ID]="$CLIENT_ID" [AZURE_TENANT_ID]="$TENANT" [AZURE_SUBSCRIPTION_ID]="$SUB")
declare -A VARS=([AZURE_RESOURCE_GROUP]="$RG" [AZURE_REGION]="$REGION" [NAME_PREFIX]="$PREFIX" [PUBLISHER_EMAIL]="$EMAIL"
                 [CUSTOM_DOMAIN_ORIGIN]="$ORIGIN" [AZURE_DEPLOYER_PRINCIPAL_ID]="$PRINCIPAL_ID" [AZURE_VIEWER_PRINCIPAL_ID]="$ME")
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
  gh api -X PUT "repos/$REPO/environments/production" >/dev/null
  for k in "${!SECRETS[@]}"; do gh secret set "$k" -R "$REPO" -b "${SECRETS[$k]}"; done
  for k in "${!VARS[@]}"; do [ -n "${VARS[$k]}" ] && gh variable set "$k" -R "$REPO" -b "${VARS[$k]}"; done
  echo "Done. Secrets, variables and the 'production' environment are set on $REPO."
else
  echo "GitHub CLI not signed in. Add these in GitHub > Settings > Secrets and variables > Actions,"
  echo "and create an environment named 'production' (Settings > Environments):"
  for k in "${!SECRETS[@]}"; do echo "  secret   $k = ${SECRETS[$k]}"; done
  for k in "${!VARS[@]}"; do echo "  variable $k = ${VARS[$k]}"; done
fi
echo
echo "Optional CDN purge after each deploy: add variables CDN_TYPE (afd or cdn), CDN_PROFILE, CDN_ENDPOINT,"
echo "and CDN_RESOURCE_GROUP if it differs. If the CDN is in another resource group, also give identity"
echo "$ID_NAME the 'CDN Endpoint Contributor' (cdn) or 'CDN Profile Contributor' (afd) role there."
