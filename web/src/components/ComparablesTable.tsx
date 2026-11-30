// The similar games a check compared against. Click a column name to sort by it, and click it
// again to flip the order. Each name links to the game's Steam page.
import { useState } from "react";
import type { Comparable } from "../types";
import { formatLongDate, formatNumber, formatPct, formatPrice } from "../format";
import { Button } from "./ui";

export type ComparableKey = "similarity_pct" | "name" | "launch_date" | "price_cents" | "year_one_reviews" | "rating_pct";

interface Column {
  key: ComparableKey;
  label: string;
  width: number;
  render: (game: Comparable) => string;
  strong?: boolean;
}

const COLUMNS: Column[] = [
  { key: "similarity_pct", label: "Match", width: 64, render: (g) => formatPct(g.similarity_pct, 1) },
  { key: "launch_date", label: "Launched", width: 104, render: (g) => (g.launch_date ? formatLongDate(g.launch_date) : "n/a") },
  { key: "price_cents", label: "Price", width: 72, render: (g) => (g.price_cents == null ? "Free" : formatPrice(g.price_cents)) },
  { key: "year_one_reviews", label: "Year 1 reviews", width: 112, render: (g) => formatNumber(g.year_one_reviews), strong: true },
  { key: "rating_pct", label: "Rating", width: 64, render: (g) => formatPct(g.rating_pct) },
];

const ROWS_SHOWN = 15;

// Sorts games by a column. Names and dates sort oldest or A first; numbers biggest first.
// Games missing the value always go last, whichever way the sort runs.
export function sortComparables(games: Comparable[], key: ComparableKey, descending: boolean): Comparable[] {
  return [...games].sort((a, b) => {
    const x = a[key];
    const y = b[key];
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
    const order = typeof x === "string" ? x.localeCompare(y as string) : (x as number) - (y as number);
    return descending ? -order : order;
  });
}

function HeaderCell({ label, active, descending, onClick }: { label: string; active: boolean; descending: boolean; onClick: () => void }) {
  return (
    <button type="button" className={active ? "active" : undefined} onClick={onClick}>
      {label}
      {active ? (descending ? " ↓" : " ↑") : ""}
    </button>
  );
}

export function ComparablesTable({ games }: { games: Comparable[] }) {
  const [sortKey, setSortKey] = useState<ComparableKey>("similarity_pct");
  const [descending, setDescending] = useState(true);
  const [showAll, setShowAll] = useState(false);

  const sortBy = (key: ComparableKey) => {
    if (key === sortKey) setDescending(!descending);
    else {
      setSortKey(key);
      setDescending(key !== "name");
    }
  };
  const sorted = sortComparables(games, sortKey, descending);
  const shown = showAll ? sorted : sorted.slice(0, ROWS_SHOWN);
  const sortLabel = sortKey === "name" ? "name" : COLUMNS.find((c) => c.key === sortKey)?.label.toLowerCase();

  return (
    <section className="card card-gap-100 table-card" aria-label="Similar games">
      <div className="label-row">
        <h2 className="body-strong">Similar games</h2>
        <p className="small muted">Sorted by {sortLabel} · click a column to sort</p>
      </div>
      <div className="table-row table-head small muted" role="row">
        <span className="col-rank">#</span>
        <span className="col-game">
          <HeaderCell label="Game" active={sortKey === "name"} descending={descending} onClick={() => sortBy("name")} />
        </span>
        {COLUMNS.map((col) => (
          <span key={col.key} className="num" style={{ width: col.width }}>
            <HeaderCell label={col.label} active={sortKey === col.key} descending={descending} onClick={() => sortBy(col.key)} />
          </span>
        ))}
      </div>
      {shown.map((game, i) => (
        <div className="table-row" role="row" key={game.app_id}>
          <span className="col-rank">{i + 1}</span>
          <span className="col-game">
            <a className="table-link" href={`https://store.steampowered.com/app/${game.app_id}`} target="_blank" rel="noreferrer">
              {game.name}
            </a>
          </span>
          {COLUMNS.map((col) => (
            <span key={col.key} className={col.strong ? "num small-strong" : "num muted"} style={{ width: col.width }}>
              {col.render(game)}
            </span>
          ))}
        </div>
      ))}
      {games.length > ROWS_SHOWN && (
        <div>
          <Button variant="subtle" onClick={() => setShowAll(!showAll)}>
            {showAll ? "Show fewer" : `Show all ${games.length}`}
          </Button>
        </div>
      )}
    </section>
  );
}
