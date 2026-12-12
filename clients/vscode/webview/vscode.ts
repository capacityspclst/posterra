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

export function post(message: FromPanel): void {
  api.postMessage(message);
}

export function saved<T>(): Partial<T> {
  return (api.getState() as Partial<T>) ?? {};
}

export function save<T>(state: T): void {
  api.setState(state);
}
