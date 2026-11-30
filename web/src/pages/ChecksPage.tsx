// The list of checks: a "+ New check" button, then one row per past check, newest first.
import { Link } from "react-router-dom";
import { api } from "../api";
import { BackLink, ButtonLink, ErrorBox } from "../components/ui";
import { formatLongDate, formatNumber, formatShare } from "../format";
import type { CheckRow } from "../types";
import { useLoad, usePageTitle } from "../useLoad";

const chevron = (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
    <path d="M6 3.5l4.5 4.5L6 12.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

// The gray line under a check's name, like "Game idea · Nov 30, 2026 · median 340 reviews".
export function describeCheck(check: CheckRow): string {
  const parts = [check.kind === "concept" ? "Game idea" : "Steam game", formatLongDate(check.created_at)];
  if (check.status === "running") parts.push("running");
  else if (check.status === "failed") parts.push("didn't finish");
  else if (check.median == null) parts.push("no similar games found");
  else {
    parts.push(`median ${formatNumber(Math.round(check.median))} first-year reviews`);
    parts.push(`${formatShare(check.share_over_1000)} got 1,000+`);
  }
  return parts.join(" · ");
}

export function ChecksPage() {
  usePageTitle("Checks");
  const { data, error, loading } = useLoad(api.checks, "checks");
  return (
    <main className="page">
      <div className="content content-narrow">
        <header className="header">
          <BackLink />
          <h1 className="title-page">Checks</h1>
          <p className="muted">
            A Steam game or a game idea, next to the most similar games from the last 6 years and how
            many reviews they got in their first year.
          </p>
        </header>
        <ButtonLink variant="primary" to="/checks/new" className="button-full">
          +&nbsp;&nbsp;New check
        </ButtonLink>
        {error && <ErrorBox message={`Couldn't load checks: ${error}`} />}
        <section className="section">
          <h2 className="small-strong muted">Past checks</h2>
          {loading && <p className="small muted">Loading...</p>}
          {data?.length === 0 && <p className="empty-note">No checks yet.</p>}
          {data?.map((check) => {
            const detail = describeCheck(check);
            return (
              <Link key={check.check_id} to={`/checks/${check.check_id}`} className="group-row">
                <span className="group-row-text">
                  <span className="body-strong">{check.name}</span>
                  <span className="small muted ellipsis" title={detail}>
                    {detail}
                  </span>
                </span>
                <span className="faint">{chevron}</span>
              </Link>
            );
          })}
        </section>
      </div>
    </main>
  );
}
