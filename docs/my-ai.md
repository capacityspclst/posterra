

### Review access or request a change

Under **Your keys and limits**, select **Access and requests** for a personal key. Choose a model to check its scope. The detail view reads the gateway's current budget period and shows the last check and reset time when available. The usage table shows the separate 30-day ledger total.

Select the requested aliases, enter the budget per period and explain the change or renewal you need. A platform admin reviews it on **Keys**. An approved change keeps the same secret and records the decision. A workspace budget or manual block can still prevent calls. Device-local reminders appear in the portal at 80% of budget or within seven days of expiry.

An authenticated owner can also read `GET /api/my-ai/keys/{key_id}/access?model={alias}`. The `reasons` array can contain multiple codes, including `expired`, `blocked`, `key_budget_exhausted`, `workspace_budget_exhausted` and `model_outside_scope`. Missing spend or workspace usage means enforcement could not be fully evaluated. This endpoint describes current configuration and usage. Model clients continue to receive the gateway's native inference errors.
