// A short guided tour of the demo: the story of finding the AI an organisation
// already pays for, bringing it onto Posterra, governing it and proving what it
// bought. Each step opens a page and says what to look at there.
//
// The public demo starts it on a first visit, and on any visit with ?tour in
// the address (a link to send prospects). The demo banner has a button to
// start it again.
import { useEffect, useRef, useState } from "react";
import { DEMO_ONLY, demoRole } from ".";
import type { PageId } from "../App";

type Step = { page: PageId; hash?: string; stage: string; title: string; body: string };

/** The organisation tour's steps. */
export const TOUR: Step[] = [
  {
    page: "home",
    stage: "Welcome",
    title: "Meet Acme, a company already using AI everywhere",
    body: "Acme has 214 people using ChatGPT, Claude, Copilot and coding tools, some on team plans and some on their own keys. This tour shows how Posterra finds that use, brings it onto one path, sets the rules and shows what it bought. It takes about two minutes.",
  },
  {
    page: "estate",
    stage: "1 · Find it",
    title: "AI estate: every AI app your people sign in to",
    body: "Posterra reads sign-ins from Entra ID and lists each AI app with who uses it and how risky it is. Acme has 9 apps, and 4 of them nobody has decided on yet. For each one you can sanction it, bring it onto Posterra or block it.",
  },
  {
    page: "usage",
    stage: "1 · Find it",
    title: "AI usage: spend that never went through Posterra",
    body: "Posterra pulls Acme's OpenAI and Anthropic organisation bills and reads Concur and Ramp for AI charged to cards and expense reports. Scroll down to see who is paying for ChatGPT, Claude and Cursor themselves, and whether they use Posterra yet. That is the spend to move over next.",
  },
  {
    page: "my-usage",
    stage: "2 · Bring it in",
    title: "What employees can see about their AI use",
    body: "Staff sign in with their company account. They see their own use and the limits and policies that apply to them. Coding-tool access and budget are available in Access & requests. There is nothing to buy and nothing to expense.",
  },
  {
    page: "approvals",
    hash: "#key-requests",
    stage: "2 · Bring it in",
    title: "Key requests: no more personal API keys",
    body: "Developers ask for access in Access & requests, and the request opens a ServiceNow ticket. Once it's approved there, a platform admin issues the key here. If it can't wait, the admin can approve first and say why on the ticket. Models and budget can change later without the developer getting a new key.",
  },
  {
    page: "policies",
    stage: "3 · Govern it",
    title: "Policies: rules on every request",
    body: "Policies run on each model call and connector action, for example blocking secrets or keeping personal data off cloud models. Try one in monitor mode first and see what it would have stopped before you enforce it.",
  },
  {
    page: "ledger",
    stage: "4 · Prove it",
    title: "AI ledger: every dollar on a person, team and cost centre",
    body: "The ledger allocates model calls, seats and GPU time to cost centres and reconciles them with the vendor bills, so finance can charge AI back like any other cost.",
  },
  {
    page: "value",
    stage: "4 · Prove it",
    title: "Value: what the spend bought",
    body: "Each use case gathers the AI cost behind one business purpose, like IT support deflection or sales proposals, and counts its outcomes: tickets resolved, proposals drafted, pull requests merged. Posterra shows the cost of each outcome, the hours saved and the return on the spend. ServiceNow posts the support numbers here every day.",
  },
  {
    page: "report",
    stage: "4 · Prove it",
    title: "Executive report: the one page for leadership",
    body: "Six months of spend, where the money went, agent risk and compliance coverage in one view, ready to send each month. That's the tour. Keep clicking around: nothing in this demo can be changed.",
  },
];

const BUILDER_TOUR: Step[] = [
  {
    page: "my-ai",
    stage: "Start",
    title: "Start in My agents",
    body: "Priya in procurement wants help comparing supplier contracts with her team's standard terms. In a live workspace, she selects Create an agent to open Studio with the first-agent guide.",
  },
  {
    page: "studio",
    stage: "Choose a template",
    title: "Start with an approved template",
    body: "An administrator approves the templates available in Studio. Priya picks a document Q&A template and adds a sample contract. Here you can see Acme’s catalog.",
  },
  {
    page: "my-ai",
    stage: "Test",
    title: "Ask a question with a known answer",
    body: "In Studio’s Playground, Priya asks when the sample contract renews and checks the answer against the contract. The public demo shows these steps as an example. Live testing happens in Studio.",
  },
  {
    page: "approvals",
    hash: "#agent-reviews",
    stage: "Review",
    title: "Send the draft to a reviewer",
    body: "Priya submits the Supplier contract checker. The reviewer can see its purpose, the components it uses, and the proposed models and budget.",
  },
  {
    page: "my-ai",
    stage: "Publish",
    title: "Come back to check the decision",
    body: "Publishing requests shows what’s waiting and any reviewer feedback. When the draft is approved, Priya opens it in Studio and publishes it. Until then, she can keep testing it in the Playground.",
  },
];

const SEEN = "posterra.tour.seen";
const TOUR_EVENT = "posterra:tour";
type TourName = "organization" | "builder";

/** Start a tour from anywhere in the console. */
export function startTour(name: TourName = "organization") {
  window.dispatchEvent(new CustomEvent<TourName>(TOUR_EVENT, { detail: name }));
}

function firstVisit(): TourName | null {
  if (!DEMO_ONLY) return null;
  const params = new URLSearchParams(window.location.search);
  if (params.has("tour")) return params.get("tour") === "builder" ? "builder" : "organization";
  // Someone viewing as a builder or employee came to look at My workspace.
  if (demoRole() !== "admin") return null;
  try {
    return window.localStorage.getItem(SEEN) === "1" ? null : "organization";
  } catch {
    return null;
  }
}

function markSeen() {
  try {
    window.localStorage.setItem(SEEN, "1");
  } catch {
    /* storage blocked: the tour may start again next visit */
  }
}

/** The tour card: shows each step on its page, with back, next and close. */
export function Tour({ go }: { go: (id: PageId, hash?: string) => void }) {
  const [position, setPosition] = useState(() => {
    const name = firstVisit();
    return name ? { name, step: 0 } : null;
  });
  const steps = position?.name === "builder" ? BUILDER_TOUR : TOUR;
  const step = position?.step ?? null;
  const headRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    const onStart = (event: Event) => {
      const name = (event as CustomEvent<TourName>).detail ?? "organization";
      setPosition({ name, step: 0 });
    };
    window.addEventListener(TOUR_EVENT, onStart);
    return () => window.removeEventListener(TOUR_EVENT, onStart);
  }, []);

  useEffect(() => {
    if (step === null) return;
    const s = steps[step];
    go(s.page, s.hash);
    headRef.current?.focus({ preventScroll: true });
    // go is a new function each render; only the step decides where to go.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [position]);

  useEffect(() => {
    if (step === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!position) return null;
  const s = steps[position.step];
  const last = position.step === steps.length - 1;
  const setStep = (step: number) => setPosition({ name: position.name, step });
  function close() {
    markSeen();
    setPosition(null);
  }

  return (
    <aside className="tour" role="dialog" aria-modal="false" aria-labelledby="tour-title">
      <div className="tour-top">
        <span className="tour-stage">{s.stage}</span>
        <span className="tour-count">
          {position.step + 1} of {steps.length}
        </span>
        <button className="tour-close" onClick={close} aria-label="Close the tour">
          ×
        </button>
      </div>
      <h2 id="tour-title" className="tour-title" ref={headRef} tabIndex={-1}>
        {s.title}
      </h2>
      <p className="tour-body">{s.body}</p>
      <div className="tour-dots" aria-hidden="true">
        {steps.map((_, i) => (
          <span key={i} className={i === position.step ? "on" : i < position.step ? "done" : ""} />
        ))}
      </div>
      <div className="tour-actions">
        {position.step > 0 ? (
          <button className="btn btn-secondary" onClick={() => setStep(position.step - 1)}>
            Back
          </button>
        ) : (
          <button className="btn btn-secondary" onClick={close}>
            Skip
          </button>
        )}
        <button className="btn btn-primary" onClick={() => (last ? close() : setStep(position.step + 1))}>
          {last ? "Finish" : "Next"}
        </button>
      </div>
    </aside>
  );
}
