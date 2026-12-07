# Approvals: review agents before they go live

With approval before publishing turned on, a builder can't make an agent live on their own. Their first **Publish** in Studio sends the agent to a reviewer, and it gets its endpoint and gateway key only once someone approves it.

## Turn it on

A platform admin opens **Governance → Approvals** in the console and clicks **Turn on**. The chart setting `platform.approvals.required` sets the starting value for a new install; after that, the console's setting wins.

```yaml
platform:
  approvals:
    required: true        # starting value; admins change it on the Approvals page
    role: loom-reviewer   # realm role that can approve
    group: loom-reviewers # Keycloak group that gets console access for reviews
```

## Who does what

| Person | What they do |
|---|---|
| Builder | Clicks **Publish** in Studio. The button then reads **Waiting for review**. If they change the agent while waiting, **Send again** updates what the reviewer sees |
| Reviewer (`loom-reviewers` group) | Opens the console, where they see **Approvals** (and My AI and Releases). They read what the agent is for, the components it's built from, and the models and budget publishing would give it, then **Approve** or **Don't approve** with a note |
| Platform admin | Can review too, and publishes their own agents without review. Turns approval on or off |

Rules Posterra enforces:

- Nobody can approve their own agent, admins included.
- **Don't approve** needs a note, which the builder sees in Studio's Publish dialog.
- The decision applies to the saved draft the reviewer saw. An edit before first publication sends the updated draft back for review. Reviewers must refresh if the request changes while they are viewing it. Drafts approved before revision tracking was introduced need a fresh review.
- Only the first publish is reviewed. Changes to a live agent go live when the builder saves, as before. An agent that is retired and published again is reviewed again.
- Until it's approved and published, an agent has no gateway key and no endpoint key. It runs only in its builder's Playground, on the shared builder key, and other agents can't call it.
- A builder can withdraw a request by retiring the agent.

## The record

Every step is in **Operations → Activity**: `agents.review_requested`, `agents.approve`, `agents.reject` (with the note), `agents.review_withdrawn`, `agents.publish` and `agents.approval_setting`. Agents waiting for review also appear under **Decisions waiting** on the Executive report.

## API

| Call | Who |
|---|---|
| `GET /api/agents/reviews` | Reviewers and admins: the setting, agents waiting, recent decisions |
| `POST /api/agents/{flow_id}/approve` with `{"revision": "...", "note": "..."}` | Reviewers and admins, not the agent's builder |
| `POST /api/agents/{flow_id}/reject` with `{"revision": "...", "note": "..."}` (required) | Reviewers and admins, not the agent's builder |
| `PUT /api/agents/approval` with `{"required": true}` | Platform admins |

Use the pending request’s `revision` from the review queue for each decision. A stale or missing revision returns HTTP 409.
