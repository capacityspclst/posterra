// Demo mode switch. Demo mode is per browser: it shows a sample organisation
// in place of this install's data, and turns changes off. Nothing is written
// to Posterra, so real records, the prompt record included, are never touched.
const KEY = "posterra.demo";
const EVENT = "posterra:demo";

// The public demo (npm run build:demo): a static copy of the console with no
// Platform API behind it. It is always in demo mode and can't leave it.
export const DEMO_ONLY = import.meta.env.VITE_DEMO_ONLY === "1";

/**
 * Whether the console is showing demo data: always on the public demo, otherwise when demo mode is
 * switched on.
 */
export function isDemo(): boolean {
  if (DEMO_ONLY) return true;
  try {
    return window.localStorage.getItem(KEY) === "1";
  } catch {
    return false;
  }
}

/** Switch demo mode on or off in this browser and reload. Not possible on the public demo. */
export function setDemo(on: boolean) {
  if (DEMO_ONLY) return;
  try {
    if (on) window.localStorage.setItem(KEY, "1");
    else window.localStorage.removeItem(KEY);
  } catch {
    /* storage blocked: demo mode can't be kept */
  }
  window.dispatchEvent(new Event(EVENT));
  // Every page reloads its data from the new source.
  window.location.reload();
}

/** The message when someone tries to change something in demo mode. */
export const DEMO_BLOCKED = "This is demo data, so changes are turned off. Leave demo mode to make changes.";

// Endpoints that always show this install: who is signed in, and its releases.
// The public demo has no install behind it, so it answers these too.
export const DEMO_PASSTHROUGH = DEMO_ONLY ? [] : ["/api/me", "/api/releases"];

/** The message when someone tries to change something on the public demo. */
export const DEMO_ONLY_BLOCKED = "This is a demo of Posterra with a sample organisation, so nothing here can be changed.";
/** Why Studio isn't in the public demo. */
export const STUDIO_DEMO_NOTE = "Posterra Studio, where people build agents, runs in a real install. The demo shows the console only.";

// Who the public demo shows Posterra as. Admins see the console and My
// workspace; builders and employees see only My workspace, with their own
// sample agents, requests and usage. Kept per browser; ?as=builder or
// ?as=employee in a link chooses it, and a tour link (?tour) shows the admin.
export type DemoRole = "admin" | "builder" | "employee";
/** The people the public demo can show Posterra as. */
export const DEMO_ROLES: { id: DemoRole; label: string; who: string }[] = [
  { id: "admin", label: "Admin", who: "Alex Morgan, platform admin" },
  { id: "builder", label: "Builder", who: "Priya Shah, builds agents in procurement" },
  { id: "employee", label: "Employee", who: "Casey Okafor, HR business partner" },
];
const ROLE_KEY = "posterra.demo.role";
const isRole = (v: string | null): v is DemoRole => DEMO_ROLES.some((r) => r.id === v);

// Read once, when the demo loads: the console rewrites the address (a tour
// moves to its first page) before anyone asks who is signed in. Changing the
// role reloads the page.
function resolveRole(): DemoRole {
  if (!DEMO_ONLY) return "admin";
  try {
    const params = new URLSearchParams(window.location.search);
    const asked = params.get("as");
    const role = isRole(asked) ? asked : params.has("tour") ? "admin" : null;
    if (role) {
      window.localStorage.setItem(ROLE_KEY, role);
      return role;
    }
    const kept = window.localStorage.getItem(ROLE_KEY);
    return isRole(kept) ? kept : "admin";
  } catch {
    return "admin";
  }
}
const ROLE = resolveRole();

/** Who the public demo shows Posterra as; admin everywhere else. */
export function demoRole(): DemoRole {
  return ROLE;
}

/** Show the public demo as someone else, reloading on the page they would start on. */
export function setDemoRole(role: DemoRole) {
  if (!DEMO_ONLY) return;
  try {
    window.localStorage.setItem(ROLE_KEY, role);
  } catch {
    /* storage blocked: the address still says who */
  }
  // Every page reloads as the new person, starting where they would.
  window.location.assign(role === "admin" ? "/home" : `/my-ai?as=${role}`);
}
