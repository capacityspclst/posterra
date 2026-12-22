# Compliance: controls rated from runtime records, and signed evidence packs

The **Compliance** page in the Posterra Admin Console rates controls from three frameworks using what Posterra records as it runs:

- the **EU AI Act** (Regulation (EU) 2024/1689);
- **ISO/IEC 42001:2023**, Annex A;
- the **NIST AI Risk Management Framework 1.0**.

Assessors usually get this evidence from forms people fill in. Posterra already holds most of it: the agent inventory, the policies and what they blocked, the audit log, alerts and the hash-chained prompt record. An **evidence pack** freezes the controls and the evidence behind them for a period, then hashes and signs the result, so an assessor can check it later. This is roadmap item 7 (release 0.6).

Platform admins and compliance officers (the legal discovery roles, `posterra-compliance` by default) can use the page.

> The pack is evidence for an assessment, not legal advice. Most runtime duties in the EU AI Act fall on deployers and providers of **high-risk** systems. Use the inventory's risk scores and your own classification to decide which agents are in scope.

## How a control is rated

Each control names the article, clause or category to look up, says in a line what it asks, and lists the evidence it draws on. A check reads that evidence and gives one of these statuses:

| Status | Meaning |
| --- | --- |
| **Met** | The evidence Posterra holds supports the control. |
| **Partial** | Some evidence, with gaps. The findings say what is missing, for example "1 agent with no current owner" or "Alerts aren't sent anywhere". |
| **Gap** | Nothing in Posterra supports it yet, for example no live policy, or logs kept for less than six months. |
| **Needs a note** | A people process Posterra can't see, such as AI literacy training or telling people they are talking to an AI. |
| **Attested** | A control that needs a note, and has one. |

Some controls also need a document Posterra doesn't hold, for example the risk management procedure (EU AI Act Article 9) or impact assessments (ISO 42001 A.5). They stay **Partial** until someone adds a note that points to it. A note never changes how a check reads the records.

Notes are kept per control, go into every pack, and are audited (`compliance.note`).

## What each framework covers

| EU AI Act | What Posterra checks |
| --- | --- |
| Article 4, AI literacy | Needs a note. |
| Article 9, risk management | Every agent has a risk score; agents without an accountable owner. Needs a note for the procedure. |
| Article 12, record-keeping | The prompt record is on, holds the period's calls, and its hash chain verifies. |
| Article 13, transparency to deployers | Needs a note. |
| Article 14, human oversight | The kill switch, owners, quarterly re-attestation and leaver checks. |
| Article 15, accuracy and robustness | Failure rate, answers judged in shadow tests, enforced policies. |
| Article 15(5), cybersecurity: access | Gateway keys against the key policy: no leaked or expired keys, each agent with its own key, rotation, expiry, prompt scanning. See [key governance](key-governance.md). |
| Article 26, deployer obligations | Logs kept at least six months (`discovery.retentionDays` of 183 or more, or 0 for forever), legal holds. |
| Article 50, transparency to people | Needs a note. |
| Article 73, serious incidents | Alerts fired, agents switched off or frozen, calls blocked, an alert destination set. Needs a note for the reporting procedure. |

| ISO/IEC 42001 Annex A | What Posterra checks |
| --- | --- |
| A.2 Policies related to AI | Live policies, enforced, replayed before going live. |
| A.3 Internal organisation | Owners for every agent, checked against HR. |
| A.4 Resources for AI systems | The agent inventory and the AI estate. |
| A.5 Impact assessment | Risk scores and owners. Needs a note for the assessments. |
| A.6 AI system life cycle | Publish, retire, policy and route changes in the audit log; replay before publish. |
| A.6.2.6 AI system operation: access and credentials | Gateway keys against the key policy: no leaked or expired keys, each agent with its own key, rotation, expiry, prompt scanning. See [key governance](key-governance.md). |
| A.7 Data for AI systems | Connections: writes, workspace limits, rate limits, what draft agents may do. |
| A.8 Information for interested parties | Needs a note. |
| A.9 Use of AI systems | Spending limits on keys; AI apps found by discovery and decided. |
| A.10 Third parties | Model providers used, cloud and local servers, third-party AI apps and their decisions. |

| NIST AI RMF | What Posterra checks |
| --- | --- |
| GOVERN 1, policies | As ISO A.2. |
| GOVERN 2, accountability | As ISO A.3. |
| GOVERN 6, third parties | As ISO A.10. |
| MAP 4, risks mapped for all components | As ISO A.4. |
| MEASURE 2, evaluated | Shadow tests with judged answers in the period. |
| MEASURE 2.7, security and resilience | Gateway keys against the key policy: no leaked or expired keys, each agent with its own key, rotation, expiry, prompt scanning. See [key governance](key-governance.md). |
| MEASURE 3, risks tracked over time | Audit events, recorded calls and actions, telemetry and alert destinations. |
| MANAGE 2, deactivate | The kill switch, leaver freezes and undoable route changes. |
| MANAGE 4, post-deployment monitoring and incidents | As EU AI Act Article 73. |

ISO 42001 clauses 4 to 10 (the management system itself) and the parts of each framework about design-time documentation are out of scope.

## Evidence

The page and every pack use the same evidence, for the period you pick (30, 90, 180 or 365 days):

- **Agent inventory:** agents by kind, owners and their HR status, attestation, risk levels, switched off.
- **Policies:** each policy's mode, points, version, who published it, and whether it was replayed; blocks, redactions and flags in the period.
- **Prompt record:** whether it is on, calls in the period, retention, purged records, active holds (counts only), exports. A pack also verifies the whole hash chain.
- **Audit log:** events, failures, people and services, and the changes that matter for oversight (policy publish, kill switch, attestations, route changes, estate decisions).
- **Incidents:** alerts that fired, kills, leaver freezes and where alerts go.
- **Model use, keys, AI estate, evaluations and connections.**

Evidence holds counts, names and settings. It never holds prompt or response text, and legal-hold matters and custodians stay out.

## Evidence packs

**Make evidence pack** picks a framework and a period. Posterra then:

1. rates every control on the period's evidence, with the notes;
2. verifies the prompt record's whole hash chain;
3. stores the pack, with the SHA-256 of its canonical JSON and an HMAC-SHA256 signature. The signing key is derived from `POSTERRA_ENCRYPTION_KEY` with its own label, so it is separate from the discovery export key.

Each pack downloads as:

- a **report**: printable HTML with every control, finding and note, the evidence tables, and the hash and signature;
- **JSON** with `pack_id`, `sha256`, `signature` and `content`.

**Verify a pack** (or `POST /api/compliance/packs/verify` with the JSON file) recomputes the hash and checks the signature. It says whether the pack is unchanged, whether this installation made it, and whether Posterra still holds it. Deleting a pack in Posterra doesn't stop copies from verifying.

Making, downloading, verifying and deleting packs are all in the audit log.

## API

| Method and path | What it does |
| --- | --- |
| `GET /api/compliance?days=90` | Every framework rated on the live evidence, the evidence, and recent packs. |
| `PUT /api/compliance/frameworks/{framework}/controls/{control}/note` | Set or clear (`{"text": ""}`) a control's note. |
| `POST /api/compliance/packs` | Make a pack: `{"framework": "eu-ai-act", "days": 90}`. |
| `GET /api/compliance/packs` and `/packs/{id}` | List packs, or one with its content. |
| `GET /api/compliance/packs/{id}/download?format=html\|json` | Download the report or the JSON. |
| `POST /api/compliance/packs/verify` | Check a downloaded JSON pack. |
| `DELETE /api/compliance/packs/{id}` | Delete a pack. |

Framework ids are `eu-ai-act`, `iso-42001` and `nist-ai-rmf`.
