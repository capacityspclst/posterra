// The agent panel's entry point: renders the panel and applies the state and
// conversation updates the extension sends.

import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import type { Item, PanelState, ToPanel } from "../src/protocol";
import { App } from "./App";
import "./styles.css";
import { post } from "./vscode";

function upsert(items: Item[], item: Item): Item[] {
  const i = items.findIndex((x) => x.id === item.id);
  if (i < 0) return [...items, item];
  const next = items.slice();
  next[i] = item;
  return next;
}

function Root() {
  const [state, setState] = useState<PanelState | null>(null);
  useEffect(() => {
    const onMessage = (e: MessageEvent<ToPanel>) => {
      const m = e.data;
      if (m.type === "state") setState(m.state);
      else if (m.type === "item") {
        setState((s) => (s?.task && s.task.id === m.taskId ? { ...s, task: { ...s.task, items: upsert(s.task.items, m.item) } } : s));
      }
    };
    window.addEventListener("message", onMessage);
    post({ type: "ready" });
    return () => window.removeEventListener("message", onMessage);
  }, []);
  return <App state={state} />;
}

const el = document.getElementById("root")!;
createRoot(el).render(<Root />);
