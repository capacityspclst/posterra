// Shown on every page while demo mode is on, so nobody mistakes the sample
// organisation for this install. Downloads of real data are stopped too.
import { useEffect, useState } from "react";
import { DEMO_BLOCKED, DEMO_ONLY, DEMO_ONLY_BLOCKED, DEMO_ROLES, STUDIO_DEMO_NOTE, demoRole, setDemo, setDemoRole } from ".";
import { startTour } from "./Tour";

/** The banner across the demo: who the demo shows Posterra as, a way to switch, and the tour. */
export function DemoBanner() {
  const [note, setNote] = useState("");
  const role = demoRole();
  const person = DEMO_ROLES.find((r) => r.id === role)!;
  // The tours walk through admin pages, so they run as the admin.
  const tour = (name?: "builder") => {
    if (role === "admin") startTour(name);
    else window.location.assign(name ? "/?tour=builder" : "/?tour");
  };
  useEffect(() => {
    // Exports and evidence packs are plain links to the API: stop them, since
    // they would download this install's real data, not the demo's.
    const onClick = (e: MouseEvent) => {
      const target = e.target as Element | null;
      if (target?.closest?.("a[href='#studio']")) {
        e.preventDefault();
        setNote(STUDIO_DEMO_NOTE);
        return;
      }
      const a = target?.closest?.("a[href^='/api/'], a[href^='/oauth2/']");
      if (!a) return;
      e.preventDefault();
      setNote(DEMO_ONLY ? DEMO_ONLY_BLOCKED : DEMO_BLOCKED);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, []);
  return (
    <div className="demo-banner" role="status">
      <span className="demo-pill">Demo</span>
      <span className="demo-text">
        {note ||
          (DEMO_ONLY
            ? role === "admin"
              ? "This is a demo of Posterra with a sample organisation, Acme. Click around: nothing here can be changed."
              : `You're seeing My workspace as ${person.who}, at Acme. Nothing here can be changed.`
            : "You're looking at a sample organisation, Acme. This install's data is unchanged, and changes are turned off.")}
      </span>
      {DEMO_ONLY && (
        <label className="demo-role">
          <span>View as</span>
          <select value={role} onChange={(e) => setDemoRole(e.target.value as typeof role)} aria-label="View the demo as">
            {DEMO_ROLES.map((r) => (
              <option key={r.id} value={r.id} title={r.who}>
                {r.label}
              </option>
            ))}
          </select>
        </label>
      )}
      <button className="btn btn-secondary demo-exit" onClick={() => tour()}>
        Organization tour
      </button>
      <button className="btn btn-secondary demo-exit" onClick={() => tour("builder")}>First-agent tour</button>
      {!DEMO_ONLY && (
        <button className="btn btn-secondary demo-exit" onClick={() => setDemo(false)}>
          Leave demo
        </button>
      )}
    </div>
  );
}
