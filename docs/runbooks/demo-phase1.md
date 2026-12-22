# Phase 1 exit demo

The six checks from the MVP plan, step by step, on one machine. Allow about 45 minutes the first time.

## Before you start

1. Install or upgrade Posterra with your profile, for example on a DGX Spark that already runs vLLM:

   ```bash
   PROFILE=dgx-spark-shared K3D_NETWORK=<vllm's docker network> ./deploy/local/bootstrap.sh
   ```

   The script builds the Platform API image from this checkout, loads it into the cluster and prints the URLs and passwords.

2. Open these in a browser. All of them use the same Posterra sign-in.

   | What | URL | Who |
   | --- | --- | --- |
   | Posterra Studio | `http://studio.<base domain>` | builders |
   | Posterra Admin Console | `http://console.<base domain>` | platform admins |
   | Traces | `http://traces.<base domain>` | everyone with a Posterra account |

3. In the console, open **Health** and check that everything shows **Up**. Open **Models** and check that the starter models are **Ready**. The gateway was set up from the chart values on first start.

## 1. A builder signs in and sees only approved components

1. Sign in to Studio as `builder` (password printed by the bootstrap script).
   - There is no second Langflow login: Studio opens straight away.
2. Open the components sidebar.
   - Only the approved categories are there, with **Posterra** at the bottom: Posterra Model, Posterra Knowledge, Posterra Agent Call.
   - There are no OpenAI, Anthropic, Ollama or custom code components.
3. Optional, as an admin: in the console's **Studio** page, untick a component and save. It disappears from the builder's sidebar after a page refresh. Tick it again.

## 2. Build a document Q&A agent from a template, without code

1. In Studio, click **New agent** and pick **Ask your documents**.
2. In **Read File**, upload one or two documents (PDF, Word or text). A policy or handbook works well.
3. Click **Playground** and ask a question whose answer is in the documents.
   - The answer cites passages like `[1]`.
   - While the agent is a draft it uses the shared builder key.

## 3. Publish it; it receives its own gateway key

1. Click **Publish**, then **Publish** again in the dialog.
2. The dialog shows:
   - the endpoint,
   - an API key (shown once),
   - a curl example,
   - the embed code.
3. Run the curl example from a terminal. You get the same kind of answer as in the Playground.
4. In the console, go to **Gateway → Keys and budgets**.
   - The agent has its own key, its allowed aliases and a dollar budget. Set a budget here if you like.

## 4. The admin deploys a new model and switches `agent-default`

Do this from the console only.

1. Go to **Models** and add the new model.
   - **On a Spark with a free GPU (`dgx-spark` profile):** under **vLLM on this cluster**, choose **Deploy a model**, pick a Hugging Face model (for example `Qwen/Qwen2.5-7B-Instruct`) and watch it go from **Downloading** to **Ready**.
   - **On `dgx-spark-shared`:** the GPU belongs to the existing vLLM server, so there's no room for a second vLLM model. Use **Ollama (in the cluster) → Pull a model** instead (for example `qwen2.5:3b`). It runs on CPU. Everything after this step is the same.
2. Go to **Gateway → Aliases and fallbacks**, click **Edit** on `agent-default`, pick the new model and save.
3. Click **Test** on the alias. The answer comes from the new model.
4. Ask the published agent again, using the same curl command as before. It answers with no change to the agent.
5. You never opened LiteLLM, vLLM, Ollama or Keycloak. **Activity** lists each change with who made it.

## 5. Stop the primary model server; the fallback answers

1. Stop the model behind `agent-default`:
   - **Managed vLLM (`dgx-spark`):** click **Stop** on the model in the Models page.
   - **`dgx-spark-shared`:** first point `agent-default` back at the existing vLLM model (Gateway → Edit), then stop that server's container, for example `docker stop <vllm container>`.
2. Ask the published agent again. It still answers, because `agent-default` falls back to `agent-fast` (set under **Gateway → Aliases and fallbacks**).
3. Start the model again with **Start**, or `docker start <vllm container>`.

## 6. Usage and traces per key

1. In the console, open **Gateway → Keys and budgets**. The agent's spend has gone up.
2. Open **Gateway → Recent calls** to see each call with its key, alias and model.
3. Open **Traces** (Langfuse). Calls from the agent are listed with the agent's key alias in their metadata.

## If something goes wrong

- **Health** shows which component is down and why a pod isn't ready.
- `kubectl -n posterra logs deploy/posterra-platform-api` shows the Platform API's view, including gateway sync and the Studio catalog.
- **Agent says "outdated components must be updated":** a Posterra component changed after the agent was built. Open the agent in Studio and accept the update prompt on the component, then save.
- The native admin screens remain available for break-glass troubleshooting:
  - LiteLLM at `http://gateway.<base domain>/ui`, platform admins only.
  - Keycloak at `http://auth.<base domain>/admin`.
