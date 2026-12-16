// Runs a shell command for the agent: no input, output captured, a time limit,
// and stopping kills the whole process group.

import { spawn } from "node:child_process";

/** How a command ended and what it printed. */
export interface RunResult {
  exitCode: number | null;
  output: string;
  timedOut: boolean;
  stopped: boolean;
}

const KEEP = 1_000_000;

/**
 * Run a shell command in the workspace with no input, streaming its output, and stop it at the time limit
 * or when the task is stopped.
 */
export function runCommand(
  command: string,
  cwd: string,
  onOutput: (chunk: string) => void,
  signal: AbortSignal,
  timeoutMs: number,
): Promise<RunResult> {
  return new Promise((resolve) => {
    const windows = process.platform === "win32";
    const child = spawn(command, {
      cwd,
      shell: windows ? true : process.env.SHELL || "/bin/sh",
      detached: !windows,
      stdio: ["ignore", "pipe", "pipe"],
      env: {
        ...process.env,
        // Keep tools from waiting on a pager or a prompt nobody can answer.
        PAGER: "cat",
        GIT_PAGER: "cat",
        GIT_TERMINAL_PROMPT: "0",
        CI: process.env.CI ?? "1",
        NO_COLOR: "1",
        FORCE_COLOR: "0",
      },
    });
    let output = "";
    let timedOut = false;
    let stopped = false;
    let done = false;
    const add = (b: Buffer) => {
      const s = b.toString("utf8");
      output += s;
      if (output.length > KEEP) output = output.slice(-KEEP);
      onOutput(s);
    };
    child.stdout?.on("data", add);
    child.stderr?.on("data", add);
    const kill = () => {
      if (child.pid === undefined || child.exitCode !== null) return;
      try {
        if (windows) spawn("taskkill", ["/pid", String(child.pid), "/T", "/F"]);
        else process.kill(-child.pid, "SIGTERM");
      } catch {
        child.kill("SIGTERM");
      }
      setTimeout(() => {
        try {
          if (!windows && child.pid !== undefined && child.exitCode === null) process.kill(-child.pid, "SIGKILL");
        } catch {
          // already gone
        }
      }, 3000).unref();
    };
    const timer = setTimeout(() => {
      timedOut = true;
      kill();
    }, timeoutMs);
    const onAbort = () => {
      stopped = true;
      kill();
    };
    signal.addEventListener("abort", onAbort, { once: true });
    const finish = (code: number | null) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      signal.removeEventListener("abort", onAbort);
      resolve({ exitCode: code, output, timedOut, stopped });
    };
    child.on("error", (err) => {
      output += `\n${err.message}`;
      finish(null);
    });
    child.on("close", (code) => finish(code));
    if (signal.aborted) onAbort();
  });
}

/** Long output for the model: the start and the end, which is where errors show up. */
export function clip(text: string, max = 20_000): string {
  const clean = stripAnsi(text);
  if (clean.length <= max) return clean;
  const head = Math.floor(max * 0.2);
  const tail = max - head;
  return `${clean.slice(0, head)}\n\n[… ${clean.length - max} characters left out …]\n\n${clean.slice(-tail)}`;
}

/** Text without terminal colour and cursor codes. */
export function stripAnsi(s: string): string {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\u001b\[[0-9;?]*[ -/]*[@-~]|\u001b\][^\u0007]*\u0007/g, "");
}
