// Shown on every page while demo mode is on, so nobody mistakes the sample
// organisation for this install. Downloads of real data are stopped too.
import { useEffect, useState } from "react";
import { DEMO_BLOCKED, DEMO_ONLY, DEMO_ONLY_BLOCKED, STUDIO_DEMO_NOTE, setDemo } from ".";
import { startTour } from "./Tour";

export function DemoBanner() {
  const [note, setNote] = useState("");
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
            ? "This is a demo of Posterra with a sample organisation, Acme. Click around: nothing here can be changed."
            : "You're looking at a sample organisation, Acme. This install's data is unchanged, and changes are turned off.")}
      </span>
      <button className="btn btn-secondary demo-exit" onClick={() => startTour()}>
        Organization tour
      </button>
      <button className="btn btn-secondary demo-exit" onClick={() => startTour("builder")}>First-agent tour</button>
      {!DEMO_ONLY && (
        <button className="btn btn-secondary demo-exit" onClick={() => setDemo(false)}>
          Leave demo
        </button>
      )}
    </div>
  );
}
