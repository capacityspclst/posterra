// The bridge to the extension.

import type { FromPanel } from "../src/protocol";

interface VsCodeApi {
  postMessage(message: unknown): void;
  getState(): unknown;
  setState(state: unknown): void;
}

declare function acquireVsCodeApi(): VsCodeApi;

const api: VsCodeApi =
  typeof acquireVsCodeApi === "function"
    ? acquireVsCodeApi()
    : { postMessage: (m) => console.log("post", m), getState: () => undefined, setState: () => undefined };

/** Send a message to the extension. */
export function post(message: FromPanel): void {
  api.postMessage(message);
}

/** The panel's saved state, kept by VS Code while the panel is hidden. */
export function saved<T>(): Partial<T> {
  return (api.getState() as Partial<T>) ?? {};
}

/** Merges into the panel's saved state, so parts of the panel keep their own drafts. */
export function save<T>(state: T): void {
  const current = (api.getState() as Record<string, unknown> | undefined) ?? {};
  api.setState({ ...current, ...state });
}
