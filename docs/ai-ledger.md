# AI ledger: every AI cost, charged to cost centres

The **AI ledger** page in the Posterra Admin Console puts a month of AI cost from every source on one bill, charges it to cost centres, and exports it for finance. It's release 0.4, item 3. It builds on the gateway's prompt record, the [AI usage](ai-usage.md) sources and the [AI estate](ai-estate.md).

## What's on the bill

| Line | Where the cost comes from |
|---|---|
| **Gateway** | Calls through Posterra to cloud providers, at the cost the gateway recorded for each call. |
| **Local GPU** | Calls through Posterra to local models (Ollama, vLLM). Each model server's monthly cost is divided by the tokens it answered that month, so every local call has a cost. |
| **Outside Posterra** | Usage from the AI usage sources. A provider's billed cost (OpenAI, Anthropic) is shared out over its API keys by their tokens. Other gateways and CSV imports carry their own cost. |
| **Seats** | Per-seat subscriptions such as ChatGPT Enterprise or Microsoft 365 Copilot: seats times the price a seat, prorated over the days the plan ran in the month. |
| **Cards and expenses** | AI vendors paid on corporate cards or claimed on expense reports, from the [card and expense sources](ai-usage.md#ai-on-corporate-cards-and-expense-reports) (Concur, Ramp, Brex, statement imports). One line per source, person and vendor, such as "Cursor paid on Ramp: 31 charges". Only US dollar charges are counted; the AI usage page lists the rest by currency. |

For each provider, the ledger deducts up to one month's Posterra gateway spend across enabled organisation sources marked as holding the gateway key. It applies the deduction in source ID order, caps it at each source’s positive billed cost, and preserves credits.

If the company card pays an OpenAI or Anthropic organisation's own bill and that organisation is also an AI usage source, leave the card out of the card source (or filter those lines from the import), or the bill counts that spend twice.

### Local model cost

Set what each model server costs a month under **Local GPU cost**: the hardware spread over its life, plus power, hosting and support. For the current month Posterra accrues the part of the month that has passed. Tokens from a local model Posterra can't tie to a server are shared across servers by their cost. A server that answered nothing in the month shows its cost as idle capacity, unallocated, instead of hiding it.

The page shows the cost per million tokens for each server, and for local models overall, next to the cloud gateway's and outside Posterra's. That's the number to compare when deciding what to run locally.

### Seats nobody uses

Enter how many people used a plan in the last 30 days (from the vendor's admin console). The ledger shows the unused seats and what they cost, and **Paid for, not used** adds them up with idle GPU capacity.

## Charging cost centres

Add cost centres with the code finance uses in the ERP, then rules that charge use to them. A rule matches one of:

| When | Matches |
|---|---|
| Workspace | The workspace (LiteLLM team) a gateway key counts against |
| Person | The Keycloak user who made a gateway call |
| Gateway key | The gateway key's alias |
| Agent | The Studio agent that made the call |
| Key, user or app outside Posterra | The principal an AI usage source reports (an OpenAI API key id, a user or service name) |
| AI usage source | The source's name or id, for everything from it |
| Seat plan | The plan's name |
| AI vendor on cards and expenses | The app paid for, such as `Cursor` or `ChatGPT`. Card lines also match **Person** (the employee's email) and **AI usage source** (the card or expense source) |

Patterns are exact values or wildcards (`sales-*`), not case-sensitive. Rules are tried in order and the first match wins; **Move up** changes the order. A seat plan can also name its cost centre directly.

Whatever no rule matches is **Unallocated**. **Not charged to anyone yet** lists the biggest unallocated costs with a **Charge to…** button that starts the rule for you.

## Invoices

Add what each vendor billed for the month. Posterra compares it with what it measured for that vendor (gateway, outside Posterra and seats) and shows the difference. Card and expense lines are left out, because those were paid directly rather than on the vendor's invoice, flagged above 5%. Invoices don't add to the bill: they check it.

## Exports

- **Export FOCUS**: one row per ledger line in the [FinOps FOCUS](https://focus.finops.org/) 1.0 columns, for FinOps tools and ERPs that read FOCUS. `ServiceCategory` is `AI and Machine Learning`; seats are `Purchase` / `Recurring`, card and expense lines `Purchase` / `One-Time` (with the app in `ResourceName`), the rest `Usage` / `Usage-Based`. Local GPU lines have `BilledCost` 0 and their allocated cost in `EffectiveCost`, because no vendor billed them. Posterra adds `x_CostCentreId`, `x_CostCentreCode`, `x_CostCentreName`, `x_LedgerCategory` and `x_Requests`, and puts the person, workspace, agent, key and source in `Tags`.
- **Chargeback CSV**: one row per cost centre with gateway, local GPU, outside Posterra, seats, cards and expenses (`cards_and_expenses_usd`, a new column before `total_usd`) and the total.

Both are for one month, need a platform admin, and are recorded in the audit log (`ledger.export`). Changes to cost centres, rules, seat plans, GPU costs and invoices are audited as `ledger.*`.

Cost per business outcome, value and return on investment are on the [Value](value.md) page.

## Not yet

- Cost centres from Workday or the ERP; for now they're entered by hand.
- Seat counts read from vendors' admin APIs (Microsoft 365 Copilot, ChatGPT Enterprise).
- Budgets and alerts per cost centre.
- Currencies other than USD.
