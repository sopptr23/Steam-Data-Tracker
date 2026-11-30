// A group's page with all its numbers (Figma: B3 · Group page).
import { useEffect } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { GamesTable } from "../components/GamesTable";
import { LineChart } from "../components/LineChart";
import { StatCard } from "../components/StatCard";
import { BackLink, ButtonLink, Card, CardHead, ErrorBox, Tabs, Tags } from "../components/ui";
import { changeTone, describeUpdated, formatChange, formatNumber, formatPrice, joinNames } from "../format";
import type { GroupPage as GroupPageData, Mover, Phrase } from "../types";
import { useLoad, usePageTitle } from "../useLoad";

const WAITING = "Fills in after the daily run";
export const POLL_MS = 10_000;

// Plain words for each collecting step, for the banner.
const STEP_NAMES: Record<string, string> = {
  ratings: "ratings and tags",
  prices: "prices",
  players: "player counts",
  steamspy: "owners and playtime",
  history: "the last 30 days of player counts",
  details: "store details",
};

// The banner shown while the app collects this group's numbers in the background.
export function RefreshBanner({ status }: { status: string }) {
  let text = "Collecting today's numbers. The page updates on its own in a few minutes.";
  if (status === "reviews") {
    text =
      "Numbers are in, now reading recent reviews (about 20 minutes). The page updates on its own.";
  } else if (STEP_NAMES[status]) {
    text = `Collecting today's numbers (now: ${STEP_NAMES[status]}). The page updates on its own.`;
  }
  return (
    <p className="notice" role="status">
      {text}
    </p>
  );
}

// The line under the peak players number. The change needs a day from last week to compare to.
function peakNote(peak: number | null, changePct: number | null): string {
  if (peak == null) return WAITING;
  if (changePct == null) return "Change vs last week shows after 7 days";
  return `${formatChange(changePct)} vs last week`;
}

function Stats({ page }: { page: GroupPageData }) {
  const s = page.stats;
  const found = s.games_tracked - s.seeds;
  return (
    <section className="stats" aria-label="Summary">
      <StatCard
        label="Peak players yesterday"
        value={s.peak_players == null ? "No data yet" : formatNumber(s.peak_players)}
        note={peakNote(s.peak_players, s.peak_change_pct)}
        noteClass={(s.peak_players != null && changeTone(s.peak_change_pct)) || "faint"}
      />
      <StatCard
        label="Average rating"
        value={s.avg_rating_pct == null ? "No data yet" : `${s.avg_rating_pct}%`}
        note="positive reviews"
      />
      <StatCard label="Games tracked" value={String(s.games_tracked)} note={`${s.seeds} picked, ${found} found`} />
      <StatCard
        label="Average price"
        value={s.avg_price_cents == null ? "No data yet" : formatPrice(s.avg_price_cents)}
        note={s.avg_price_cents == null ? WAITING : `${s.on_sale} on sale today`}
      />
    </section>
  );
}

function PhraseCard({ title, subtitle, phrases }: { title: string; subtitle: string; phrases: Phrase[] }) {
  return (
    <Card>
      <CardHead title={title} subtitle={subtitle} />
      {phrases.length === 0 && <p className="empty-note">Not enough reviews saved yet.</p>}
      {phrases.map((p) => (
        <div className="line-row" key={p.text}>
          <span>{p.text}</span>
          <span className="num muted" style={{ width: 96 }}>
            {formatNumber(p.reviews)} reviews
          </span>
        </div>
      ))}
    </Card>
  );
}

function MoversCard({ movers }: { movers: Mover[] }) {
  return (
    <Card>
      <CardHead title="Biggest movers this week" subtitle="Change in peak players vs last week" />
      {movers.length === 0 && <p className="empty-note">Needs two weeks of daily numbers.</p>}
      {movers.map((m) => (
        <div className="line-row" key={m.app_id}>
          <span>{m.name}</span>
          <span className="num muted" style={{ width: 96 }}>
            {formatNumber(m.peak)} peak
          </span>
          <span className={`num small-strong ${changeTone(m.change_pct)}`} style={{ width: 56 }}>
            {formatChange(m.change_pct)}
          </span>
        </div>
      ))}
    </Card>
  );
}

function reviewsNote(count: number): string {
  if (count === 0) return "Based on the 100 newest English reviews per game, once collected.";
  return `Based on ${formatNumber(count)} recent English reviews.`;
}

// The players chart, biggest movers and shared tags.
function OverviewTab({ page }: { page: GroupPageData }) {
  return (
    <>
      <Card gap={400}>
        <div className="label-row">
          <h2 className="body-strong">Peak players, last 30 days</h2>
          <p className="small muted">Daily peak, all {page.stats.games_tracked} games added up</p>
        </div>
        <LineChart
          points={page.players_series}
          emptyMessage="No player history yet. It shows up a few minutes after this group is collected."
        />
      </Card>
      <div className="two-up">
        <MoversCard movers={page.movers} />
        <Card gap={300}>
          <h2 className="body-strong">Common tags</h2>
          {page.top_tags.length > 0 ? <Tags labels={page.top_tags} /> : <p className="empty-note">No tags yet.</p>}
        </Card>
      </div>
    </>
  );
}

// What players like and don't like, from the saved reviews.
function ReviewsTab({ page }: { page: GroupPageData }) {
  return (
    <>
      <div className="two-up">
        <PhraseCard title="What players like" subtitle="Words that show up more in positive reviews" phrases={page.likes} />
        <PhraseCard
          title="What players don't like"
          subtitle="Words that show up more in negative reviews"
          phrases={page.dislikes}
        />
      </div>
      <p className="small faint">{reviewsNote(page.review_count)}</p>
    </>
  );
}

function GroupDetails({ page }: { page: GroupPageData }) {
  const seeds = joinNames(page.seeds.map((s) => s.name));
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "overview";
  return (
    <>
      <div className="header-row">
        <header className="header">
          <BackLink />
          <h1 className="title-page">{page.name}</h1>
          <p className="small muted">
            {page.stats.games_tracked} games · made from {seeds} · updated {describeUpdated(page.updated_on)}
          </p>
        </header>
        <div className="confirm">
          <ButtonLink variant="subtle" to={`/groups/${page.slug}/edit`}>
            Edit group
          </ButtonLink>
          <ButtonLink variant="neutral" href={api.exportUrl(page.slug)} download>
            Export CSV
          </ButtonLink>
        </div>
      </div>
      {page.refreshing && <RefreshBanner status={page.refreshing} />}
      <Stats page={page} />
      <Tabs
        label="Group details"
        active={tab}
        onChange={(id) => setParams({ tab: id }, { replace: true })}
        tabs={[
          { id: "overview", label: "Overview", content: <OverviewTab page={page} /> },
          { id: "reviews", label: "Reviews", content: <ReviewsTab page={page} /> },
          { id: "games", label: `Games (${page.games.length})`, content: <GamesTable games={page.games} /> },
        ]}
      />
    </>
  );
}

export function GroupPage() {
  const { slug = "" } = useParams();
  const { data, error, loading, reload } = useLoad(() => api.group(slug), slug);
  usePageTitle(data?.name ?? "Group");
  // While the group is being collected, check back every few seconds so new numbers show up.
  const refreshing = data?.refreshing;
  useEffect(() => {
    if (!refreshing) return;
    const timer = setInterval(reload, POLL_MS);
    return () => clearInterval(timer);
  }, [refreshing, reload]);
  return (
    <main className="page">
      <div className="content">
        {loading && !data && <p className="small muted">Loading...</p>}
        {error && !data && (
          <>
            <BackLink />
            <ErrorBox message={`Couldn't load this group: ${error}`} />
          </>
        )}
        {data && <GroupDetails page={data} />}
      </div>
    </main>
  );
}
