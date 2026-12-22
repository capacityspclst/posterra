# Approvals: review agents before they go live

With approval before publishing turned on, a builder can't make an agent live on their own. In Studio, **Submit for review** sends the draft to a reviewer. After approval, **Publish agent** creates its endpoint and gateway key.

## Turn it on

A platform admin opens **Approvals** in the console and clicks **Turn on**. The chart setting `platform.approvals.required` sets the starting value for a new install; after that, the console's setting wins.

```yaml
platform:
  approvals:
    required: true        # starting value; admins change it on the Approvals page
    role: posterra-reviewer   # realm role that can approve
    group: posterra-reviewers # Keycloak group that gets console access for reviews
```

## Who does what

| Person | What they do |
|---|---|
| Builder | Clicks **Submit for review** in Studio. **My workspace → My agents** shows the status, reviewer note, and a link to the draft. If they edit the draft while waiting, **Resubmit for review** updates what the reviewer sees |
| Reviewer (`posterra-reviewers` group) | Opens the console, where they see **Approvals** and can switch to **My workspace**. They read what the agent is for, the components it's built from, and the models and budget publishing would give it, then **Approve** or **Don't approve** with a note |
| Platform admin | Can review too, and publishes their own agents without review. Turns approval on or off |

Rules Posterra enforces:

- Nobody can approve their own agent, admins included.
- **Don't approve** needs a note, which appears in the workspace and in Studio.
- The decision applies to the saved draft the reviewer saw. An edit before first publication sends the updated draft back for review. Reviewers must refresh if the request changes while they are viewing it. Drafts approved before revision tracking was introduced need a fresh review.
- Only the first publish is reviewed. Changes to a live agent go live when the builder saves, as before. An agent that is retired and published again is reviewed again.
- Until it's approved and published, an agent has no gateway key and no endpoint key. It runs only in its builder's Playground, on the shared builder key, and other agents can't call it.
- A builder can withdraw a request by retiring the agent.

## The record

Every step is in **Platform settings → Activity**: `agents.review_requested`, `agents.approve`, `agents.reject` (with the note), `agents.review_withdrawn`, `agents.publish` and `agents.approval_setting`. Agents waiting for review also appear under **Decisions waiting** on the Executive report.

## API

| Call | Who |
|---|---|
| `GET /api/agents/reviews` | Reviewers and admins: the setting, agents waiting, recent decisions |
| `POST /api/agents/{flow_id}/approve` with `{"revision": "...", "note": "..."}` | Reviewers and admins, not the agent's builder |
| `POST /api/agents/{flow_id}/reject` with `{"revision": "...", "note": "..."}` (required) | Reviewers and admins, not the agent's builder |
| `PUT /api/agents/approval` with `{"required": true}` | Platform admins |

Use the pending request’s `revision` from the review queue for each decision. A stale or missing revision returns HTTP 409.

## Skills

Every version of a skill for [Posterra Code](posterra-code.md#for-platform-admins) is reviewed before developers get it, whether or not agent approval is turned on. Skills waiting appear at the top of **Approvals**, and the console's badge counts them.

| Person | What they do |
|---|---|
| Builder | Adds a skill, or a new version of one, from **Skills** in My workspace. A new version replaces one still waiting |
| Reviewer | Reads the `SKILL.md`, the `posterra.yaml`, the groups it goes to and the files changed since the live version, then **Approve** or **Don't approve** with a note. The console flags a version that reaches more groups or asks for a higher level than the live one |
| Platform admin | Can review too. Their own versions go live without review. Makes an earlier version live again, retires and restores skills |

Rules Posterra enforces:

- Nobody approves their own version, admins included.
- **Don't approve** needs a note, which the author sees on the skill.
- The decision is for the exact version the reviewer saw: its files and checksum can't change afterwards. A version that's been replaced or decided returns HTTP 409.
- Approving a version newer than the live one makes it live; developers get it at their next configuration refresh. A retired skill reaches nobody.

The record: `skills.add`, `skills.version`, `skills.approve`, `skills.reject` (with the note), `skills.live`, `skills.retire` and `skills.restore`, each with the version's checksum and groups. The calls are in [ide-api.md](ide-api.md#skills).
