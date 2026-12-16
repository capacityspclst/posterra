import { Fragment, type ReactNode, useState } from "react";
import { api, type Release, type ReleaseHistory } from "../api";
import { Alert, Badge, Card, Empty, PageHeader, useLoad } from "../ui";

// The notes are CHANGELOG.md bullets. Render the little Markdown they use
// (**bold**, `code`, [links](url) and "#12" pull request references) as React
// elements, never as HTML.
const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|#\d+\b)/g;

function inline(text: string, repo: string): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{inline(part.slice(2, -2), repo)}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 1) return <code key={i}>{part.slice(1, -1)}</code>;
    const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
    if (link) {
      const href = /^https?:\/\//.test(link[2]) ? link[2] : `${repo}/blob/main/${link[2].replace(/^\.?\//, "")}`;
      return (
        <a key={i} href={href} target="_blank" rel="noreferrer">
          {link[1]}
        </a>
      );
    }
    const pr = /^#(\d+)$/.exec(part);
    if (pr && repo) {
      return (
        <a key={i} href={`${repo}/pull/${pr[1]}`} target="_blank" rel="noreferrer" title={`Pull request ${pr[1]}`}>
          #{pr[1]}
        </a>
      );
    }
    return <Fragment key={i}>{part}</Fragment>;
  });
}

function longDate(iso: string): string {
  if (!iso) return "";
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
}

function ReleaseCard({ release, current, repo, first }: { release: Release; current: string; repo: string; first: boolean }) {
  const unreleased = release.version === "Unreleased";
  const [open, setOpen] = useState(first);
  const total = release.sections.reduce((a, s) => a + s.items.length, 0);
  return (
    <li className={release.version === current ? "current" : ""}>
      <Card
        className="release"
        title={
          <span className="row">
            <span>{unreleased ? "Unreleased" : `Posterra ${release.version}`}</span>
            {release.title && <span className="muted release-title">{release.title}</span>}
          </span>
        }
        actions={
          <span className="row">
            {release.version === current && <Badge tone="ok">Running</Badge>}
            {unreleased && <Badge tone="info">Not released yet</Badge>}
            {release.date && <span className="muted small">{longDate(release.date)}</span>}
          </span>
        }
      >
        {release.summary && <p className="release-summary">{inline(release.summary, repo)}</p>}
        <div className="row spread" style={{ marginBottom: open ? 12 : 0 }}>
          <div className="count-chips">
            {release.sections.map((s) => (
              <Badge key={s.name} tone={s.name === "Added" ? "ok" : s.name === "Fixed" ? "info" : s.name.startsWith("Upgrade") ? "warn" : "muted"}>
                {s.items.length} {s.name.toLowerCase()}
              </Badge>
            ))}
          </div>
          {total > 0 && (
            <button className="link-btn" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
              {open ? "Hide the notes" : `Show all ${total} notes`}
            </button>
          )}
        </div>
        {open &&
          release.sections.map((s) => (
            <div key={s.name} className="release-section">
              <h3>{s.name}</h3>
              <ul>
                {s.items.map((item, i) => (
                  <li key={i}>{inline(item, repo)}</li>
                ))}
              </ul>
            </div>
          ))}
      </Card>
    </li>
  );
}

/** The Releases page: what changed in each version. */
export default function Releases() {
  const { data, error, loading } = useLoad(() => api.get<ReleaseHistory>("/api/releases"));
  const releases = data?.releases ?? [];
  const latest = releases.find((r) => r.version !== "Unreleased");
  const behind = data && latest && latest.version !== data.current;

  return (
    <>
      <PageHeader
        title="Releases"
        lead={data ? `You're running Posterra ${data.current}. What changed in each release, newest first.` : "What changed in each release, newest first."}
        actions={
          data?.repository && (
            <a className="btn btn-secondary" href={`${data.repository}/blob/main/CHANGELOG.md`} target="_blank" rel="noreferrer">
              Changelog on GitHub ↗
            </a>
          )
        }
      />
      <Alert>{error}</Alert>
      {behind && (
        <Alert tone="info">
          These notes go up to {latest.version}, but the Platform API reports {data.current}. The console and the Platform API image may be from different
          builds.
        </Alert>
      )}
      {!loading && !error && releases.length === 0 && <Empty>No release notes were found in this build.</Empty>}
      <ol className="timeline">
        {releases.map((r, i) => (
          <ReleaseCard
            key={r.version}
            release={r}
            current={data?.current ?? ""}
            repo={data?.repository ?? ""}
            first={i === 0 || (i === 1 && releases[0].version === "Unreleased" && releases[0].sections.length === 0)}
          />
        ))}
      </ol>
    </>
  );
}
