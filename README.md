# Serverless contact form on Azure

```
Browser ──> Blob Storage static website (index.html)
        ──HTTPS──> API Management (Consumption): CORS, rate limit
        ──HTTPS + secret header──> Azure Functions (Python, Flex Consumption): validation
        ──managed identity──> Cosmos DB (serverless): container "contacts"
```
Everything is pay-per-use. There are no servers or always-on plans.

## What's in this folder

| Path | Purpose |
|---|---|
| `deploy.sh` | One command that creates and deploys everything |
| `infra/azuredeploy.json` | ARM template for all Azure resources |
| `function/function_app.py` | `POST /api/submit`: validates name, email, city, message and saves them to Cosmos DB |
| `function/host.json`, `requirements.txt` | Functions runtime settings and dependencies |
| `web/index.html` | The form page (HTML, CSS and JavaScript in one file) |
| `web/config.js` | API address and key for the page. `deploy.sh` writes this for you. |

## Deploy (about 10 minutes, mostly API Management)

Easiest: open **Azure Cloud Shell (Bash)** in the portal, upload this folder (or the zip, then `unzip`), and run:

```bash
cd serverless-form
chmod +x deploy.sh
./deploy.sh rg-contact-form eastus you@example.com
```

Arguments: resource group, region, your email (used as the API Management publisher contact), and an optional name prefix (default `form`).
At the end it prints the website address. Open it and submit the form.

**See the data:** Azure portal > your Cosmos DB account > **Data Explorer** > `appdb` > `contacts` > Items.

## Updating

- **Changed the page?** Rerun `./deploy.sh` with the same arguments, or upload only the web files:
  `az storage blob upload-batch --account-name <webStorageName> --auth-mode key -d '$web' -s web --overwrite`
- **Changed the function?** Rerun `./deploy.sh`.

## Security and cost notes

- The browser key in `config.js` is public by design: anyone can read it in the page source. It isn't a secret. It identifies the website so API Management can apply the overall rate limit (`maxSubmissionsPerMinute`, default 30/min). Only your website's address is allowed by CORS.
- The function rejects any call that doesn't come through API Management (secret `x-apim-secret` header).
- A hidden "honeypot" field catches simple bots. For heavier spam, add a CAPTCHA (e.g. Cloudflare Turnstile or reCAPTCHA) and verify it in the function.
- No storage or Cosmos keys are used by the function. It uses a managed identity.
- Region must support Functions **Flex Consumption** and API Management **Consumption** (eastus, eastus2 and westeurope do).

## Remove everything

```bash
az group delete -n rg-contact-form --yes
```
