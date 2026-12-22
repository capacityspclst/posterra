# Cloud providers and key management

How an admin connects a frontier or cloud LLM provider and manages gateway keys, all from the Posterra Admin Console. Design: [ADR-0007](../adr/0007-cloud-providers-and-key-management.md).

## Connect a provider

1. Open **Models → Cloud providers**.
2. Under **Connect a provider**, pick one: Anthropic, OpenAI, Azure OpenAI, AWS Bedrock, Google Vertex AI, Google Gemini API, Databricks, Groq, Mistral AI, xAI, OpenRouter, or an OpenAI-compatible endpoint.
3. Fill in the form. Each provider asks only for what it needs:

   | Provider | You need |
   |---|---|
   | Anthropic, OpenAI, Gemini, Groq, Mistral, xAI, OpenRouter | An API key |
   | Azure OpenAI | Endpoint (`https://<resource>.openai.azure.com`), API key, API version. Models are your **deployment names**. |
   | AWS Bedrock | Region, access key id and secret (session token for temporary credentials). Turn on model access in the Bedrock console first. |
   | Google Vertex AI | Project id, location, and a service account key (JSON) with the Vertex AI User role |
   | Databricks | Serving endpoints URL (`https://<workspace>.cloud.databricks.com/serving-endpoints`) and an access token |
   | OpenAI-compatible | Base URL ending in `/v1`, plus an API key if it needs one |

4. Click **Test connection**. Posterra checks the sign-in and, if you name a model, makes one real call through the gateway. Then click **Connect**.
5. **Add models.** Posterra lists the models your account can use, or suggests some for Bedrock, Vertex and Azure, where you can also type any model id. Tick the models you want and give each an **alias**:
   - a new name, for example `agent-frontier`, creates that alias;
   - an existing alias, for example `agent-reasoning`, adds the model to it, so requests are load balanced across its models.
6. On **Gateway → Aliases and fallbacks**, set fallbacks. For example, `agent-reasoning` can use Claude and fall back to `agent-default` on the local GPU. Click **Test** to send one request.

The key you entered is stored encrypted and never shown again; the console shows only its last four characters. To change it, open **Credentials**, enter the new value and save. The gateway switches to the new key with no gap in service.

**Prices.** Dollar budgets use the gateway's price list for public models. For an Azure deployment or a Databricks endpoint, click **Price** on the model and set a price per million tokens, or name the model to price it as (for example `gpt-5`).

## Issue and manage keys

Open **Gateway → Keys and budgets**. Every key is listed here: people, workspaces, services, and agents (agents get their key when they are published).

- **Issue a key.** Choose who it is for (a person, a workspace, or a service), tick the aliases it may use, and optionally set a dollar budget per day, week or month, requests or tokens per minute, and an expiry. The key is shown once, with a curl example. Copy it and hand it over.
- **Edit.** Change the aliases, budget, limits or expiry. Changes take effect at once.
- **Block / Unblock.** Stops the key working without deleting it.
- **Rotate.** Issues a new key with the same settings. The old one keeps working for the grace period you choose (none, 5 minutes, 1 hour, 1 day or 7 days), then is deleted. Agent keys rotate with nothing to change in Studio.
- **Revoke.** Deletes the key at once. To end an agent's key, retire the agent instead.
- **Activity.** Shows every admin change to the key, across rotations, and its recent calls with cost.

**Workspace budgets** cap the spend of every key in a workspace: its people's keys, shared keys and agents. Key budgets still apply inside that cap.

**Price of local models.** Local models cost nothing per call, but budgets are in dollars, so local calls count at a set price per million tokens (default $1). Lower it to let keys use the GPU more freely, or raise it to make local use count more.

Every action above is in **Activity**, with who did it. No secret is ever written there.

## Use a key

Keys work with any OpenAI-compatible client, pointed at the gateway:

```bash
curl http://gateway.posterra.localtest.me/v1/chat/completions \
  -H "Authorization: Bearer $POSTERRA_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "agent-default", "messages": [{"role": "user", "content": "Hello"}]}'
```

The `model` is an alias the key is allowed to use. Asking for any other alias, or exceeding the budget or rate limits, returns an error from the gateway.
