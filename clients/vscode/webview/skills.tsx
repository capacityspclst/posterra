// Skills in the panel: the cards a task starts from, the short form with a
// skill's questions, and the suggestion shown while the developer types.

import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { money } from "../src/budget";
import type { AskSpec, Level, PanelState, SkillCard } from "../src/protocol";
import { LEVEL_NAMES, mayDo, minLevel } from "../src/skills/levels";
import type { Suggestion } from "../src/skills/match";
import { Icon, skillIcon } from "./icons";
import { post, save, saved } from "./vscode";

const SOURCE_TAG: Record<SkillCard["source"], string | null> = {
  organisation: "Your organisation",
  repository: "This project",
  user: "Yours",
  "built-in": null,
};

/** A skill the developer picked, and what they had typed. */
export interface Picked {
  name: string;
  /** Text the developer typed before picking, kept as "Anything else". */
  note: string;
}

function costText(hint: [number, number] | null): string | null {
  if (!hint) return null;
  const [lo, hi] = hint;
  if (hi < 0.01) return "Usually less than a cent.";
  return `Usually about ${money(lo)}–${money(hi)}.`;
}

/** The skill cards on the new-task screen, with any skills that didn't load. */
export function SkillCards({ state, onPick }: { state: PanelState; onPick: (p: Picked) => void }) {
  const [problemsOpen, setProblemsOpen] = useState(false);
  return (
    <section className="skills" aria-labelledby="skills-title">
      <h2 id="skills-title">What can I help with{state.workspace ? ` in ${state.workspace}` : ""}?</h2>
      {!state.workspace && <p className="muted">Open a folder so Posterra Code can read and change your code.</p>}
      <div className="skill-grid">
        {state.skills.map((s) => {
          const tag = SOURCE_TAG[s.source];
          return (
            <button type="button" key={s.name} className="skill-card" onClick={() => onPick({ name: s.name, note: "" })} title={s.description}>
              <span className="skill-icon" aria-hidden="true">
                {skillIcon(s.icon)}
              </span>
              <span className="skill-main">
                <span className="skill-title">{s.title}</span>
                <span className="skill-desc">{s.description}</span>
                {(s.readOnly || tag || s.matched) && (
                  <span className="skill-meta">
                    {s.matched && <span className="tag fit">Fits this project</span>}
                    {s.readOnly && <span className="tag">Reads only</span>}
                    {tag && <span className="tag">{tag}</span>}
                  </span>
                )}
              </span>
            </button>
          );
        })}
      </div>
      {state.skillProblems.length > 0 && (
        <div className="skill-problems">
          <button type="button" className="link small" aria-expanded={problemsOpen} onClick={() => setProblemsOpen(!problemsOpen)}>
            <Icon.chevron open={problemsOpen} /> {state.skillProblems.length} skill{state.skillProblems.length === 1 ? "" : "s"} couldn't load
          </button>
          {problemsOpen && (
            <ul className="muted small">
              {state.skillProblems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

type Choices = Record<string, { label: string; value: string }[]>;

interface FormDraft {
  form?: { name: string; answers: Record<string, string>; text: string };
}

function Question({
  q,
  value,
  choices,
  loading,
  onChange,
  onEnter,
  first,
}: {
  q: AskSpec;
  value: string;
  choices: { label: string; value: string }[];
  loading: boolean;
  onChange: (v: string) => void;
  onEnter: () => void;
  first: boolean;
}) {
  const id = `q-${q.id}`;
  const fixed = q.choices.length > 0;
  const picked = choices.some((c) => c.value === value);
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && !e.nativeEvent.isComposing) {
      e.preventDefault();
      onEnter();
    }
  };
  return (
    <fieldset className="question-field">
      <legend id={`${id}-label`}>
        {q.question}
        {q.optional && <span className="muted small"> (optional)</span>}
      </legend>
      {choices.length > 0 && (
        <div className="choice-list" role="radiogroup" aria-labelledby={`${id}-label`}>
          {choices.map((c) => (
            <button
              type="button"
              key={c.value}
              role="radio"
              aria-checked={value === c.value}
              className={`choice${value === c.value ? " on" : ""}`}
              title={c.value}
              onClick={() => onChange(value === c.value ? "" : c.value)}
            >
              <span className="choice-dot" aria-hidden="true" />
              <span className={c.value.startsWith("@") ? "mono" : ""}>{c.label}</span>
            </button>
          ))}
        </div>
      )}
      {loading && !fixed && choices.length === 0 && <div className="muted small">Looking for choices…</div>}
      {!fixed && (
        <input
          id={id}
          className="text-input"
          autoFocus={first}
          value={picked ? "" : value}
          placeholder={choices.length ? "Or type your own" : (q.placeholder ?? "")}
          aria-labelledby={`${id}-label`}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKey}
        />
      )}
      {q.placeholder && choices.length > 0 && !fixed && <div className="muted small">{q.placeholder}</div>}
    </fieldset>
  );
}

/** A picked skill's questions, before it starts. */
export function SkillForm({ state, picked, onBack }: { state: PanelState; picked: Picked; onBack: () => void }) {
  const skill = state.skills.find((s) => s.name === picked.name);
  const draft = saved<FormDraft>().form;
  const [answers, setAnswers] = useState<Record<string, string>>(() => (draft?.name === picked.name ? draft.answers : {}));
  const [text, setText] = useState(() => (draft?.name === picked.name ? draft.text : picked.note));
  const [choices, setChoices] = useState<Choices>({});
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);

  useEffect(() => save<FormDraft>({ form: { name: picked.name, answers, text } }), [picked.name, answers, text]);

  useEffect(() => {
    seq.current++;
    const mine = seq.current;
    setLoading(true);
    post({ type: "skillChoices", name: picked.name, seq: mine });
    const onMessage = (e: MessageEvent) => {
      const m = e.data;
      if (m?.type === "skillChoices" && m.seq === mine) {
        setChoices(m.choices ?? {});
        setLoading(false);
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [picked.name]);

  if (!skill) {
    return (
      <div className="skill-form">
        <p className="muted">That skill is no longer available.</p>
        <button type="button" className="btn" onClick={onBack}>
          Back to skills
        </button>
      </div>
    );
  }

  const level: Level = minLevel(state.level, skill.level);
  const lines = mayDo(level, skill.readOnly, state.autoApprove);
  const missing = skill.ask.filter((q) => !q.optional && !answers[q.id]?.trim());
  const blocked = state.connection.state !== "ready" && state.connection.state !== "offline";
  const cost = costText(skill.costHint);
  const start = () => {
    if (missing.length || blocked) return;
    post({ type: "runSkill", name: skill.name, answers, text });
    save<FormDraft>({ form: undefined });
  };

  return (
    <form
      className="skill-form"
      onSubmit={(e) => {
        e.preventDefault();
        start();
      }}
    >
      <div className="skill-form-head">
        <button type="button" className="icon-btn" aria-label="Back to skills" title="Back" onClick={onBack}>
          {Icon.back()}
        </button>
        <span className="skill-icon" aria-hidden="true">
          {skillIcon(skill.icon)}
        </span>
        <h2>{skill.title}</h2>
      </div>
      <p className="muted">{skill.description}</p>
      {skill.ask.map((q, i) => (
        <Question
          key={q.id}
          q={q}
          first={i === 0}
          value={answers[q.id] ?? ""}
          choices={choices[q.id] ?? []}
          loading={loading}
          onChange={(v) => setAnswers({ ...answers, [q.id]: v })}
          onEnter={start}
        />
      ))}
      <fieldset className="question-field">
        <legend id="q-more-label">
          Anything else I should know? <span className="muted small">(optional)</span>
        </legend>
        <textarea
          className="text-input"
          rows={2}
          value={text}
          autoFocus={skill.ask.length === 0}
          aria-labelledby="q-more-label"
          placeholder="Details that help, such as when it started or what you already tried"
          onChange={(e) => setText(e.target.value)}
        />
      </fieldset>
      <div className="may-do" aria-label="What Posterra Code will be allowed to do">
        <div className="may-do-title">
          {Icon.shield()} What I'll do · {LEVEL_NAMES[level]}
        </div>
        <ul>
          {lines.map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
        {level !== state.level && <div className="muted small">This skill runs at {LEVEL_NAMES[level]}, below your {LEVEL_NAMES[state.level]} setting.</div>}
        {cost && <div className="muted small">{cost} Your spend shows in the badge at the top.</div>}
      </div>
      <div className="skill-form-actions">
        <button type="submit" className="btn primary" disabled={missing.length > 0 || blocked}>
          {skill.readOnly ? "Start" : level === "guided" ? "Start with a plan" : "Start"}
        </button>
        <button type="button" className="btn" onClick={onBack}>
          Cancel
        </button>
        {missing.length > 0 && <span className="muted small">Answer “{missing[0].question}” to start.</span>}
      </div>
    </form>
  );
}

/** "This looks like Fix a failing test", above the chat box. */
export function SuggestionBar({ suggestion, onUse, onDismiss }: { suggestion: Suggestion; onUse: () => void; onDismiss: () => void }) {
  const because = useMemo(() => suggestion.because.slice(0, 3).map((w) => `“${w}”`).join(", "), [suggestion]);
  return (
    <div className="suggestion" role="status">
      <span className="skill-icon small" aria-hidden="true">
        {skillIcon(suggestion.skill.icon)}
      </span>
      <span className="suggestion-text">
        This looks like <strong>{suggestion.skill.title}</strong>
        <span className="muted"> · you said {because}</span>
      </span>
      <button type="button" className="btn small-btn" onClick={onUse}>
        Use it
      </button>
      <button type="button" className="icon-btn" aria-label="Not this skill" title="Not this skill" onClick={onDismiss}>
        {Icon.x()}
      </button>
    </div>
  );
}
