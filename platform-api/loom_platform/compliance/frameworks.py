"""Frameworks and their controls, each mapped to the runtime evidence that
supports it and a check that rates it from that evidence.

Statuses:
  met       the evidence Posterra holds supports the control
  partial   some evidence, with gaps the findings name
  gap       nothing in Posterra supports it yet
  manual    a people process Posterra can't see: add a note pointing to it
  attested  a manual control with a note

Control titles paraphrase the framework; the reference names the article,
clause or category to look up. This is evidence for an assessor, not legal
advice, and only a part of each framework is about runtime behaviour.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Check = Callable[[dict[str, Any]], tuple[str, list[str]]]


@dataclass(frozen=True)
class Control:
    """One control of a framework: its reference in the standard, what it asks, the
    evidence Posterra shows for it, and the check that rates it from live records
    (None when only a person can rate it).
    """

    id: str
    ref: str
    title: str
    asks: str
    evidence: tuple[str, ...] = ()
    check: Check | None = None
    # A control that also needs a document Posterra doesn't hold (for example an
    # impact assessment): rated at most partial until someone adds a note.
    needs_note: str = ""


@dataclass(frozen=True)
class Framework:
    """A framework Posterra rates (EU AI Act, ISO/IEC 42001, NIST AI RMF): its scope
    and controls.
    """

    id: str
    name: str
    short: str
    scope: str
    controls: tuple[Control, ...]


def _n(n: int, one: str, many: str | None = None) -> str:
    """A count with its noun, singular or plural: '1 agent', '3 agents'."""
    return f"{n} {one if n == 1 else (many or one + 's')}"


# ---------------------------------------------------------------- checks
def logging(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate record-keeping: whether the prompt record is on, how many calls it holds
    for the period, and whether its hash chain verifies.
    """
    r = ev["record"]
    if not r["enabled"]:
        return "gap", ["The prompt record (legal discovery) is turned off, so model calls aren't logged."]
    f = [f"{_n(r['in_period'], 'model call')} recorded in the period, {r['total']:,} in all."]
    if r["first_record_at"]:
        f.append(f"Records go back to {r['first_record_at'][:10]}.")
    chain = r.get("chain")
    if chain:
        if chain["ok"]:
            f.append(
                f"Hash chain verified over {chain['checked']:,} records ({chain['purged']:,} purged by retention)."
            )
        else:
            f.append(f"Hash chain check found {_n(chain['problems'], 'problem')}.")
            return "gap", f
    else:
        f.append("The hash chain is verified when a pack is made.")
    return ("met" if r["in_period"] else "partial"), f + ([] if r["in_period"] else ["No calls in this period."])


def retention(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate retention: how long records are kept, and active legal holds."""
    r = ev["record"]
    days = r["retention_days"]
    f = ["Records are kept forever." if days == 0 else f"Records are kept for {days} days."]
    f.append(f"{_n(r['active_holds'], 'legal hold')} active; held records are never purged.")
    if not r["enabled"]:
        return "gap", ["The prompt record is turned off.", *f]
    if days and days < 183:
        return "gap", [*f, "Logs must be kept for at least six months: raise discovery.retentionDays to 183 or more."]
    return "met", f


def inventory(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate the AI inventory: how many agents are listed, by kind, how many have an
    owner, and AI apps found in the estate.
    """
    i = ev["inventory"]
    if not i["total"]:
        return "gap", ["The agent inventory is empty."]
    kinds = ", ".join(f"{n} {k}" for k, n in sorted(i["by_kind"].items()))
    f = [f"{_n(i['total'], 'agent')} in the inventory ({kinds}).", f"{i['with_owner']} have an owner."]
    if ev["estate"]["apps"]:
        f.append(f"{_n(ev['estate']['apps'], 'AI app')} found by discovery.")
    return ("met" if not i["no_owner"] else "partial"), f + (
        [f"{_n(i['no_owner'], 'agent')} without an owner."] if i["no_owner"] else []
    )


def risk(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate risk assessment: how many agents are high or medium risk, and how many have
    no owner or an owner who left.
    """
    i = ev["inventory"]
    if not i["total"]:
        return "gap", ["No agents to assess: the inventory is empty."]
    f = [
        f"Every agent has a risk score from its permissions, data reach, models, spend and failures: "
        f"{i['high_risk']} high, {i['medium_risk']} medium."
    ]
    open_ = i["no_owner"] + i["owner_left"]
    if open_:
        f.append(f"{_n(open_, 'agent')} without an accountable owner (none, or the owner has left).")
    return ("met" if not open_ else "partial"), f


def oversight(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate human oversight: owners confirming their agents on time (attestation),
    agents with no owner or whose owner left (from HR sources), and agents switched
    off.
    """
    i = ev["inventory"]
    if not i["total"]:
        return "gap", ["No agents in the inventory to oversee."]
    f = [
        "Every agent has a kill switch that blocks its keys and its Connector Hub actions.",
        f"{i['attested_current']} of {i['total']} agents re-attested by their owner "
        f"in the last {i['attest_days']} days.",
    ]
    if i["switched_off"]:
        f.append(f"{_n(i['switched_off'], 'agent')} switched off or frozen now.")
    gaps = []
    if i["attestation_overdue"]:
        gaps.append(f"{_n(i['attestation_overdue'], 'attestation')} overdue.")
    if i["no_owner"] or i["owner_left"]:
        gaps.append(f"{_n(i['no_owner'] + i['owner_left'], 'agent')} with no current owner.")
    if not i["hr_sources"]:
        gaps.append("No HR source (Workday or Entra ID) is set for leaver checks.")
    return ("met" if not gaps else "partial"), f + gaps


def policies(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate policy controls: live policies at the gateway and at connectors, enforcing
    or monitoring, whether they were replayed before going live, and what they
    blocked, redacted or flagged.
    """
    p = ev["policies"]
    if not p["live"]:
        return "gap", ["No policy is live."]
    f = [
        f"{_n(p['live'], 'live policy', 'live policies')} ({p['enforce']} enforced, {p['monitor']} monitor only): "
        f"{p['at_gateway']} at the gateway, {p['at_connector']} at connector actions.",
        f"In the period they blocked {p['blocked']:,}, redacted {p['redacted']:,} and flagged {p['flagged']:,} calls.",
        f"{p['replayed']} of {p['live']} were replayed against past traffic before going live.",
    ]
    ok = p["enforce"] > 0 and p["replayed"] == p["live"]
    return ("met" if ok else "partial"), f


def robustness(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate accuracy and robustness: failed calls, shadow-test scores and enforcing
    policies.
    """
    u, e, p = ev["usage"], ev["evaluation"], ev["policies"]
    f = [f"{u['failure_rate']:.1%} of {u['calls']:,} model calls failed in the period."]
    if e["scored_in_period"]:
        f.append(f"{_n(e['scored_in_period'], 'answer')} judged in shadow tests (mean score {e['mean_score']}).")
    else:
        f.append("No answers were judged in shadow tests in the period.")
    f.append(f"{_n(p['enforce'], 'policy', 'policies')} enforced at runtime.")
    if u["failure_rate"] >= 0.05 or not p["enforce"]:
        return "partial", f
    return ("met" if e["scored_in_period"] else "partial"), f


def measurement(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate measurement: shadow tests that judge models on real traffic."""
    e = ev["evaluation"]
    if not e["tests"]:
        return "gap", ["No shadow tests: model quality isn't measured on real traffic yet."]
    f = [f"{_n(e['tests'], 'shadow test')}, {e['running']} running, {e['applied']} applied as route changes."]
    if e["scored_in_period"]:
        f.append(f"{_n(e['scored_in_period'], 'answer')} judged in the period, mean score {e['mean_score']}.")
        return "met", f
    return "partial", [*f, "None judged in this period."]


def incidents(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate incident handling: alerts fired (critical ones too), where alerts go,
    agents switched off or frozen when their owner left, and blocked calls.
    """
    x = ev["incidents"]
    f = [
        f"{_n(x['alerts'], 'alert')} fired in the period ({x['critical']} critical).",
        f"{_n(x['agents_switched_off'], 'agent')} switched off and "
        f"{x['agents_frozen_leaver']} frozen after the owner left.",
        f"Policies blocked {_n(ev['policies']['blocked'], 'call')}.",
    ]
    if not x["alert_destinations"]:
        return "partial", [*f, "Alerts aren't sent anywhere: add an alert destination in Observability."]
    return "met", [*f, f"Alerts go to {_n(x['alert_destinations'], 'destination')}."]


def monitoring(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate monitoring: audit events and who made them, alert and telemetry
    destinations, and model calls and connector actions in the period.
    """
    a, x, u = ev["audit"], ev["incidents"], ev["usage"]
    f = [
        f"{a['events']:,} audit events from "
        f"{_n(a['actors'], 'person or service', 'people and services')} in the period.",
        f"{u['calls']:,} model calls and {ev['connectors']['calls']:,} connector actions recorded.",
        f"{_n(x['telemetry_destinations'], 'telemetry destination')} enabled.",
    ]
    if not a["events"] and not u["calls"]:
        return "gap", f
    return ("met" if x["alert_destinations"] else "partial"), f + (
        [] if x["alert_destinations"] else ["No alert destination is set."]
    )


def lifecycle(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate change management: notable changes in the audit log (publish, retire,
    policies, routes) and policies replayed before going live.
    """
    a, p = ev["audit"], ev["policies"]
    changes = _action_counts(a["notable"])
    f = [
        "Agent publish and retire, policy publish, kill switch and route changes are in the audit log.",
        f"{_n(len(a['notable']), 'such change')} in the period"
        + (f" ({', '.join(f'{n} {k}' for k, n in changes)})." if changes else "."),
    ]
    if p["live"] and p["replayed"] < p["live"]:
        return "partial", [*f, f"{p['live'] - p['replayed']} live policies weren't replayed before going live."]
    return ("met" if a["events"] else "partial"), f


def data(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate data access: which business systems agents reach through the Connector Hub,
    what draft agents may do there, writes, denials and rate limits.
    """
    c = ev["connectors"]
    if not c["enabled"]:
        return "met", ["No business systems are connected, so agents reach no company data through Posterra."]
    full = c["draft_access"].get("full", 0)
    f = [
        f"{_n(c['enabled'], 'connection')}: {c['allow_write']} allow writes, "
        f"{c['workspace_scoped']} limited to workspaces, "
        f"{c['rate_limited']} rate limited.",
        f"{c['calls']:,} actions in the period, {c['writes']:,} writes, {c['denied']:,} refused.",
    ]
    gaps = []
    if full:
        gaps.append(f"{_n(full, 'connection')} let unpublished (draft) agents write.")
    unlimited = c["enabled"] - c["rate_limited"]
    if unlimited:
        gaps.append(f"{_n(unlimited, 'connection')} with no rate limit.")
    return ("met" if not gaps else "partial"), f + gaps


def use(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate acceptable use: spending limits on keys and the AI apps people use outside
    Posterra.
    """
    k, s = ev["keys"], ev["estate"]
    f = [
        f"{k['with_budget']} of {_n(k['active'], 'active key')} and {k['agent_keys_with_budget']} of "
        f"{_n(k['agent_keys'], 'agent key')} have a spending limit.",
    ]
    if s["apps"]:
        f.append(f"Discovery found {_n(s['apps'], 'AI app')}; {s['undecided']} still need a decision.")
    else:
        f.append("No discovery scan or log import yet, so AI use outside Posterra isn't covered.")
    ok = s["apps"] and not s["undecided"] and k["with_budget"] == k["active"]
    return ("met" if ok else "partial"), f


def third_party(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate third-party AI: the model providers used, cloud and local model servers,
    and outside AI apps still waiting for a decision.
    """
    u, s = ev["usage"], ev["estate"]
    prov = ", ".join(f"{p} ({n:,})" for p, n in list(u["providers"].items())[:6]) or "none"
    f = [
        f"Model providers used in the period: {prov}.",
        f"{u['model_servers']['cloud']} cloud and {u['model_servers']['local']} local model servers are configured.",
    ]
    if not s["apps"]:
        return "partial", [*f, "No discovery scan yet, so third-party AI apps aren't listed."]
    status = ", ".join(f"{n} {k}" for k, n in sorted(s["by_status"].items()))
    f.append(f"Third-party AI apps: {status}.")
    return ("met" if not s["undecided"] else "partial"), f


def accountability(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate accountability: agents with a named owner, and owners who have left."""
    i = ev["inventory"]
    if not i["total"]:
        return "gap", ["The agent inventory is empty."]
    f = [
        f"{i['with_owner']} of {_n(i['total'], 'agent')} have a named owner.",
        f"{i['owner_checked']} owners checked against HR or Entra ID; {i['owner_left']} have left.",
    ]
    return ("met" if not (i["no_owner"] or i["owner_left"]) else "partial"), f


def deactivate(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate the ability to switch AI off: agents switched off or frozen when their
    owner left, and route changes applied.
    """
    i, x = ev["inventory"], ev["incidents"]
    if not i["total"]:
        return "gap", ["No agents in the inventory."]
    return "met", [
        "Any agent can be switched off from the inventory: its keys are blocked and Connector Hub actions refused.",
        f"Used {_n(x['agents_switched_off'], 'time')} in the period; "
        f"{x['agents_frozen_leaver']} agents frozen automatically when the owner left.",
        f"Shadow-tested route changes can be undone in one step ({ev['evaluation']['applied']} applied now).",
    ]


def credentials(ev: dict[str, Any]) -> tuple[str, list[str]]:
    """Rate credential management: key hygiene findings, leaked keys and the key
    policy.
    """
    k = ev["keys"]
    h, p = k["hygiene"], k["policy"]
    by = h["by_finding"]
    f = [
        f"{_n(h['keys'], 'live gateway key')}: {h['clean']} with no findings, {h['agents_with_own_key']} "
        "Studio agents with their own key."
    ]
    f.append(
        f"Policy: keys replaced every {p['max_age_days']} days"
        if p["max_age_days"]
        else "Policy: keys are kept and extended in place, and replaced only when one leaks"
    )
    f[-1] += f"; expired keys are frozen until an admin extends them; expiry warnings {p['warn_days']} days ahead" + (
        ", expiry required on new keys." if p["require_expiry"] else "."
    )
    f.append(
        "Prompts are scanned for leaked keys"
        + (" and leaked keys are blocked at once." if p["auto_block_leaked"] else ".")
        if p["scan_prompts"]
        else "Prompts are not scanned for leaked keys."
    )
    problems = []
    if k["open_leaks"]:
        problems.append(f"{_n(k['open_leaks'], 'leaked key')} not yet rotated.")
    if by.get("shared_by_agents") or by.get("person_key_in_agent"):
        n = by.get("shared_by_agents", 0) + by.get("person_key_in_agent", 0)
        problems.append(f"{_n(n, 'key')} shared between agents or lent to an agent by a person.")
    if by.get("rotation_due"):
        problems.append(f"{_n(by['rotation_due'], 'key')} overdue for rotation.")
    if by.get("no_expiry"):
        problems.append(f"{_n(by['no_expiry'], 'key')} with no expiry date.")
    if not h["keys"]:
        return "gap", ["No gateway keys yet."]
    if by.get("frozen"):
        f.append(f"{_n(by['frozen'], 'key')} frozen after expiring: refused until an admin extends or revokes it.")
    if k["open_leaks"]:
        return "gap", f + problems
    if problems or not p["scan_prompts"]:
        return "partial", f + problems
    return "met", f


def _action_counts(rows: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """The five most frequent actions among audit rows, with counts."""
    out: dict[str, int] = {}
    for r in rows:
        out[r["action"]] = out.get(r["action"], 0) + 1
    return sorted(out.items(), key=lambda x: -x[1])[:5]


# ---------------------------------------------------------------- frameworks
EU = Framework(
    id="eu-ai-act",
    name="EU AI Act",
    short="EU AI Act",
    scope=(
        "Regulation (EU) 2024/1689. Most runtime duties fall on deployers and providers of high-risk systems; "
        "use the inventory risk scores to decide which agents are in scope."
    ),
    controls=(
        Control(
            "art-4",
            "Article 4",
            "AI literacy",
            "Staff who operate or use AI systems have enough AI literacy for their role.",
            check=None,
        ),
        Control(
            "art-9",
            "Article 9",
            "Risk management",
            "Risks of each AI system are identified, assessed and managed across its life.",
            ("inventory",),
            risk,
            needs_note="Link the risk management procedure that uses these scores.",
        ),
        Control(
            "art-12",
            "Article 12",
            "Record-keeping",
            "AI systems log events automatically, so their use can be traced.",
            ("record", "audit"),
            logging,
        ),
        Control(
            "art-13",
            "Article 13",
            "Transparency and instructions for deployers",
            "People running an AI system know what it does, its limits and how to oversee it.",
            ("inventory", "policies"),
            None,
        ),
        Control(
            "art-14",
            "Article 14",
            "Human oversight",
            "Named people can oversee each system and stop it.",
            ("inventory", "incidents"),
            oversight,
        ),
        Control(
            "art-15",
            "Article 15",
            "Accuracy, robustness and cybersecurity",
            "Systems perform consistently, are measured, and resist misuse.",
            ("usage", "evaluation", "policies"),
            robustness,
        ),
        Control(
            "art-15-access",
            "Article 15(5)",
            "Cybersecurity: access to AI systems",
            "Access to AI systems is protected against misuse: credentials expire and rotate, leaked ones are stopped, "
            "and each agent acts under its own identity.",
            ("keys", "audit"),
            credentials,
        ),
        Control(
            "art-26",
            "Article 26",
            "Deployer obligations: monitoring and logs",
            "Deployers monitor operation and keep the logs the system generates for at least six months.",
            ("record", "audit", "incidents"),
            retention,
        ),
        Control(
            "art-50",
            "Article 50",
            "Transparency to people",
            "People are told when they interact with an AI system or see AI-generated content.",
            check=None,
        ),
        Control(
            "art-73",
            "Article 73",
            "Serious incident reporting",
            "Serious incidents are detected, recorded and reported.",
            ("incidents", "policies"),
            incidents,
            needs_note="Link the procedure for reporting serious incidents to the authority.",
        ),
    ),
)

ISO = Framework(
    id="iso-42001",
    name="ISO/IEC 42001:2023 Annex A",
    short="ISO 42001",
    scope=(
        "Annex A control objectives of the AI management system standard. "
        "Clauses 4 to 10 (the management system itself) are out of scope here."
    ),
    controls=(
        Control(
            "a2",
            "A.2",
            "Policies related to AI",
            "AI policy is defined, documented and enforced.",
            ("policies",),
            policies,
        ),
        Control(
            "a3",
            "A.3",
            "Internal organisation",
            "Roles and responsibilities for AI are defined and assigned.",
            ("inventory",),
            accountability,
        ),
        Control(
            "a4",
            "A.4",
            "Resources for AI systems",
            "The AI systems, models, data and tools in use are documented.",
            ("inventory", "estate", "usage"),
            inventory,
        ),
        Control(
            "a5",
            "A.5",
            "Assessing impacts of AI systems",
            "The impact of each AI system on people and the organisation is assessed.",
            ("inventory",),
            risk,
            needs_note="Link the impact assessments for high-risk agents.",
        ),
        Control(
            "a6",
            "A.6",
            "AI system life cycle",
            "Systems are verified before release, changes are controlled, and operation is monitored.",
            ("audit", "policies", "evaluation"),
            lifecycle,
        ),
        Control(
            "a6-access",
            "A.6.2.6",
            "AI system operation: access and credentials",
            "Operating AI systems includes controlling who and what can use them, with credentials that are managed "
            "through their life.",
            ("keys", "audit"),
            credentials,
        ),
        Control(
            "a7",
            "A.7",
            "Data for AI systems",
            "The data AI systems reach is known and controlled.",
            ("connectors", "record"),
            data,
        ),
        Control(
            "a8",
            "A.8",
            "Information for interested parties",
            "Users and affected people get the information they need about AI systems.",
            check=None,
        ),
        Control(
            "a9",
            "A.9",
            "Use of AI systems",
            "AI is used responsibly and within its intended purpose, including AI people bring themselves.",
            ("keys", "estate", "policies"),
            use,
        ),
        Control(
            "a10",
            "A.10",
            "Third-party and customer relationships",
            "Responsibilities with suppliers of models and AI apps are managed.",
            ("usage", "estate"),
            third_party,
        ),
    ),
)

NIST = Framework(
    id="nist-ai-rmf",
    name="NIST AI Risk Management Framework 1.0",
    short="NIST AI RMF",
    scope="The categories of the Govern, Map, Measure and Manage functions that runtime records can support.",
    controls=(
        Control(
            "govern-1",
            "GOVERN 1",
            "Policies, processes and procedures",
            "Policies for managing AI risk are in place and applied.",
            ("policies",),
            policies,
        ),
        Control(
            "govern-2",
            "GOVERN 2",
            "Accountability",
            "People are accountable for each AI system.",
            ("inventory",),
            accountability,
        ),
        Control(
            "govern-6",
            "GOVERN 6",
            "Third-party risk",
            "Risks from third-party models, data and software are addressed.",
            ("usage", "estate"),
            third_party,
        ),
        Control(
            "map-4",
            "MAP 4",
            "Risks mapped for all components",
            "Risks and benefits are mapped for every AI system, including third-party ones.",
            ("inventory", "estate"),
            inventory,
        ),
        Control(
            "measure-2",
            "MEASURE 2",
            "Evaluated for trustworthy characteristics",
            "Systems are tested and evaluated, including on real use.",
            ("evaluation", "usage"),
            measurement,
        ),
        Control(
            "measure-2-7",
            "MEASURE 2.7",
            "Security and resilience evaluated",
            "AI system security is evaluated and documented, including how access credentials are protected.",
            ("keys", "audit"),
            credentials,
        ),
        Control(
            "measure-3",
            "MEASURE 3",
            "Risks tracked over time",
            "Mechanisms track identified risks as systems run.",
            ("audit", "incidents", "inventory"),
            monitoring,
        ),
        Control(
            "manage-2",
            "MANAGE 2",
            "Supersede, disengage or deactivate",
            "Systems can be switched off or rolled back when they behave badly.",
            ("inventory", "incidents"),
            deactivate,
        ),
        Control(
            "manage-4",
            "MANAGE 4",
            "Post-deployment monitoring and incidents",
            "Systems are monitored after release and incidents are tracked and responded to.",
            ("incidents", "audit"),
            incidents,
        ),
    ),
)

FRAMEWORKS: dict[str, Framework] = {f.id: f for f in (EU, ISO, NIST)}


def rate(fw: Framework, ev: dict[str, Any], notes: dict[str, Any]) -> list[dict[str, Any]]:
    """Each control with its status, findings and any note people added."""
    out = []
    for c in fw.controls:
        note = notes.get(f"{fw.id}/{c.id}") or None
        if c.check is None:
            status, findings = ("attested" if note else "manual"), []
            if not note:
                findings = [
                    "Posterra can't see this. Add a note that points to the evidence "
                    "(a policy, training record or notice)."
                ]
        else:
            status, findings = c.check(ev)
            if c.needs_note and not note:
                findings = [*findings, c.needs_note]
                if status == "met":
                    status = "partial"
        out.append(
            {
                "id": c.id,
                "ref": c.ref,
                "title": c.title,
                "asks": c.asks,
                "evidence": list(c.evidence),
                "status": status,
                "findings": findings,
                "note": note,
            }
        )
    return out


def summarise(controls: list[dict[str, Any]]) -> dict[str, int]:
    """How many controls are met, attested, partial, gaps and manual."""
    out = {"met": 0, "attested": 0, "partial": 0, "gap": 0, "manual": 0}
    for c in controls:
        out[c["status"]] += 1
    return out
