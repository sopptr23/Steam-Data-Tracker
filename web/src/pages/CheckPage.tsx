// One check's page: how the similar games did in their first year and, for a game that's out,
// how its reviews so far compare. While the check runs, the page shows the current step and
// checks back every few seconds.
import { useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { describeAttention, hypeNote } from "../components/Attention";
import { ComparablesTable } from "../components/ComparablesTable";
import { EstimateCard } from "../components/EstimateCard";
import { ForecastCard } from "../components/ForecastCard";
import { OutcomeChart } from "../components/OutcomeChart";
import { PaceChart } from "../components/PaceChart";
import { StatCard } from "../components/StatCard";
import { BackLink, Button, Card, CardHead, ErrorBox, Tabs, Tags } from "../components/ui";
import { formatAge, formatLongDate, formatMonth, formatMonths, formatNumber, formatPrice, formatShare, joinNames } from "../format";
import type { Attention, Check, CheckResult, OutcomeSummary, Pace } from "../types";
import { useLoad, usePageTitle } from "../useLoad";

export const CHECK_POLL_MS = 3_000;
const FULL_YEAR_MONTHS = 12;

function priceText(cents: number | null, kind: Check["kind"]): string {
  if (cents != null && cents > 0) return formatPrice(cents);
  return kind === "concept" ? "Free" : "Free or no price";
}

// The gray line under the title, like "Steam game · out since Aug 15, 2026 · $14.99".
export function describeTarget(check: Check, result: CheckResult): string {
  const target = result.target;
  const parts = [check.kind === "concept" ? "Game idea" : "Steam game"];
  if (check.kind === "steam_game") {
    parts.push(target.launch_date ? `out since ${formatLongDate(target.launch_date)}` : "not out yet");
  }
  parts.push(priceText(target.price_cents, check.kind));
  if (check.inputs.release_month) parts.push(`planned for ${formatMonth(check.inputs.release_month)}`);
  return parts.join(" · ");
}

function share(summary: OutcomeSummary, threshold: number): number | null {
  return summary.share_over.find(([t]) => t === threshold)?.[1] ?? null;
}

function Stats({ summary }: { summary: OutcomeSummary }) {
  const of = `of ${summary.count} similar games`;
  return (
    <section className="stats" aria-label="Summary">
      <StatCard
        label="Median first-year reviews"
        value={formatNumber(Math.round(summary.median))}
        note={`Middle half: ${formatNumber(Math.round(summary.p25))} to ${formatNumber(Math.round(summary.p75))}`}
      />
      <StatCard label="Got 100+ reviews" value={formatShare(share(summary, 100))} note={of} />
      <StatCard label="Got 1,000+ reviews" value={formatShare(share(summary, 1000))} note={of} />
      <StatCard label="Got 10,000+ reviews" value={formatShare(share(summary, 10000))} note={of} />
    </section>
  );
}

// The sentence above the pace chart.
export function describePace(pace: Pace, ageDays: number | null): string {
  const reviews = `${formatNumber(pace.reviews)} reviews`;
  const ahead = `more than ${Math.round(pace.ahead_of_pct)}% of similar games had`;
  if (pace.age_months >= FULL_YEAR_MONTHS) return `${reviews} in its first year, ${ahead} in theirs.`;
  const age = ageDays != null ? formatAge(ageDays) : formatMonths(pace.age_months);
  return `${reviews} after ${age}, ${ahead} at the same age.`;
}

function PaceCard({ pace, result }: { pace: Pace; result: CheckResult }) {
  const start = pace.similar_start;
  return (
    <Card gap={400}>
      <CardHead title="Reviews so far" subtitle={describePace(pace, result.target.age_days)} />
      {start && pace.age_months < FULL_YEAR_MONTHS && (
        <p className="small">
          The {start.count} similar games that started closest to this got a median of{" "}
          <span className="small-strong">{formatNumber(Math.round(start.median))}</span> reviews in their first year
          (middle half {formatNumber(Math.round(start.p25))} to {formatNumber(Math.round(start.p75))}).
        </p>
      )}
      {result.target.reviews_by_month && (
        <PaceChart
          curve={pace.curve}
          byMonth={result.target.reviews_by_month}
          ageMonths={pace.age_months}
          reviews={pace.reviews}
        />
      )}
    </Card>
  );
}

export const LOOSE_MATCH_PCT = 60;
export const FEW_GAMES = 10;

// How close the similar games are. Below 60% the tags overlap only partly, so say so plainly.
export function matchNote(medianPct: number): string {
  const base = `The middle match is ${Math.round(medianPct)}% by tags.`;
  if (medianPct >= LOOSE_MATCH_PCT) return base;
  return `${base} That's a loose match, so read these numbers as a rough guide only.`;
}

// True when the forecast starts from the game's followers and wishlist rank.
export function usesFollowers(result: CheckResult): boolean {
  return (result.forecast ?? []).some((f) => f.method === "followers");
}

function notes(result: CheckResult): string[] {
  const count = result.summary?.count ?? 0;
  const found = `Compared with ${count} games that launched 1 to 6 years ago and match at least ${Math.round(result.min_similarity_pct)}% by Steam tags, out of ${formatNumber(result.candidates_checked)} found by searching for ${joinNames(result.search_tags)}.`;
  const lines = [found + (result.same_price_band ? " Only games in the same price range were kept." : "")];
  if (result.similarity_median != null) lines.push(matchNote(result.similarity_median));
  if (count > 0 && count < FEW_GAMES) lines.push(`Only ${count} close games turned up, so these numbers can swing a lot.`);
  lines.push("Reviews stand in for sales. Steam doesn't share sales numbers, but review counts follow them roughly.");
  if (usesFollowers(result)) {
    lines.push("The forecast starts from its followers and wishlist rank. The other numbers use only tags and price.");
  } else if (!result.pace) {
    lines.push("Only tags and price are used. Wishlists, followers, trailers, timing and marketing aren't, and they matter a lot.");
  }
  lines.push("Games that were taken off Steam can't be found, so the numbers lean a little high.");
  lines.push(`Checked on ${formatLongDate(result.checked_on)}.`);
  return lines;
}

function OverviewTab({ check, result }: { check: Check; result: CheckResult }) {
  const pace = result.pace;
  const fullYear = pace && pace.age_months >= FULL_YEAR_MONTHS;
  return (
    <>
      {/* Checks saved before the forecast used followers show today's estimates on their own. */}
      {result.launch_week === undefined &&
        !result.target.launch_date &&
        check.estimates &&
        check.estimates.length > 0 && <EstimateCard estimates={check.estimates} />}
      {result.forecast && result.forecast.length > 0 && (
        <ForecastCard check={check} forecasts={result.forecast} launchWeek={result.launch_week} />
      )}
      {pace && <PaceCard pace={pace} result={result} />}
      {!pace && result.target.age_days != null && (
        <p className="notice">
          Out for {formatAge(result.target.age_days)} with {formatNumber(result.target.reviews_so_far)} reviews. That's too
          early to compare with similar games, so run it again after its first week.
        </p>
      )}
      {result.summary && (
        <Card gap={400}>
          <CardHead title="First-year reviews of similar games" subtitle="One dot per game, on a log scale. Point at a dot for its name." />
          <OutcomeChart
            games={result.comparables}
            median={result.summary.median}
            marker={fullYear ? { value: pace.reviews, label: `This game ${formatNumber(pace.reviews)}` } : undefined}
          />
        </Card>
      )}
      <section className="section" aria-label="How this was worked out">
        <h2 className="small-strong muted">How this was worked out</h2>
        <ul className="notes small muted">
          {notes(result).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>
    </>
  );
}

// "Run again" and "Delete check", which asks right on the page before deleting (no pop-up).
function CheckActions({ check }: { check: Check }) {
  const navigate = useNavigate();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fail = (err: Error) => {
    setBusy(false);
    setError(err.message);
  };
  const rerun = () => {
    setBusy(true);
    api.startCheck(check.inputs).then((started) => navigate(`/checks/${started.check_id}`), fail);
  };
  const remove = () => {
    setBusy(true);
    api.deleteCheck(check.check_id).then(() => navigate("/checks"), fail);
  };
  return (
    <div className="confirm">
      {!asking && (
        <>
          <Button variant="neutral" disabled={busy || check.status === "running"} onClick={rerun}>
            Run again
          </Button>
          <Button variant="subtle" className="button-danger" disabled={busy} onClick={() => setAsking(true)}>
            Delete check
          </Button>
        </>
      )}
      {asking && (
        <>
          <span className="small">Delete this check?</span>
          <Button variant="primary" disabled={busy} onClick={remove}>
            Yes, delete
          </Button>
          <Button variant="subtle" disabled={busy} onClick={() => setAsking(false)}>
            Cancel
          </Button>
        </>
      )}
      {error && <ErrorBox message={error} />}
    </div>
  );
}

function Finished({ check, result }: { check: Check; result: CheckResult }) {
  const [params, setParams] = useSearchParams();
  if (!result.summary) {
    return (
      <p className="empty-note">
        No close matches (at least {Math.round(result.min_similarity_pct)}% by tags) from the last 6 years turned up
        {result.same_price_band ? " in this price range" : ""}. Try other tags{result.same_price_band ? " or any price" : ""}.
        Broad tags like Co-op or Indie only count when paired with a more specific one.
      </p>
    );
  }
  return (
    <>
      <Stats summary={result.summary} />
      <Tabs
        label="Check details"
        active={params.get("tab") ?? "overview"}
        onChange={(id) => setParams({ tab: id }, { replace: true })}
        tabs={[
          { id: "overview", label: "Overview", content: <OverviewTab check={check} result={result} /> },
          {
            id: "games",
            label: `Similar games (${result.comparables.length})`,
            content: <ComparablesTable games={result.comparables} />,
          },
        ]}
      />
    </>
  );
}

// The newest followers and rank, falling back on what was saved when the check ran.
function attentionOf(check: Check): Attention | null {
  if (check.attention) return check.attention;
  const t = check.result?.target;
  if (!t || t.followers == null) return null;
  return {
    followers: t.followers,
    followers_on: null,
    followers_week_ago: null,
    wishlist_rank: t.wishlist_rank ?? null,
    wishlist_out_of: t.wishlist_out_of ?? null,
    rank_on: null,
  };
}

function CheckDetails({ check }: { check: Check }) {
  const result = check.result;
  const attention = attentionOf(check);
  const attentionLine = attention ? describeAttention(attention) : "";
  const hype = hypeNote(attention, Boolean(result?.target.launch_date), result ? usesFollowers(result) : false);
  return (
    <>
      <div className="header-row">
        <header className="header">
          <BackLink to="/checks" label="Checks" />
          <h1 className="title-page">{check.name}</h1>
          {result && <p className="small muted">{describeTarget(check, result)}</p>}
          {attentionLine && <p className="small">{attentionLine}</p>}
        </header>
        <CheckActions check={check} />
      </div>
      {result && result.target.tags.length > 0 && <Tags labels={result.target.tags} />}
      {check.status === "done" && hype && <p className="notice">{hype}</p>}
      {check.status === "running" && (
        <p className="notice" role="status">
          {check.progress ?? "Starting"}. A check takes a minute or two; the page updates on its own.
        </p>
      )}
      {check.status === "failed" && <ErrorBox message={`This check didn't finish. ${check.error ?? ""}`.trim()} />}
      {check.status === "done" && result && <Finished check={check} result={result} />}
    </>
  );
}

export function CheckPage() {
  const id = Number(useParams().id);
  const { data, error, loading, reload } = useLoad(() => api.check(id), String(id));
  usePageTitle(data?.name ?? "Check");
  const running = data?.status === "running";
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(reload, CHECK_POLL_MS);
    return () => clearInterval(timer);
  }, [running, reload]);
  return (
    <main className="page">
      <div className="content">
        {loading && !data && <p className="small muted">Loading...</p>}
        {error && !data && (
          <>
            <BackLink to="/checks" label="Checks" />
            <ErrorBox message={`Couldn't load this check: ${error}`} />
          </>
        )}
        {/* Keyed by ID so "Run again" opens the new check with fresh buttons. */}
        {data && <CheckDetails key={data.check_id} check={data} />}
      </div>
    </main>
  );
}
