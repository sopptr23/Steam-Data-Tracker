// The sortable games table at the bottom of a group's page. Click a column name to sort by it,
// and click it again to flip the order.
import { useState } from "react";
import type { GameRow } from "../types";
import { formatNumber, formatPct, formatPrice } from "../format";
import { Button } from "./ui";

export type SortKey =
  | "similarity_pct"
  | "name"
  | "peak_players"
  | "rating_pct"
  | "recent_pct"
  | "review_count"
  | "price_cents";

interface Column {
  key: SortKey;
  label: string;
  width: number;
  render: (game: GameRow) => string;
  strong?: boolean;
}

const COLUMNS: Column[] = [
  { key: "similarity_pct", label: "Match", width: 64, render: (g) => formatPct(g.similarity_pct, 1), strong: true },
  { key: "peak_players", label: "Peak players", width: 96, render: (g) => formatNumber(g.peak_players) },
  { key: "rating_pct", label: "All-time", width: 64, render: (g) => formatPct(g.rating_pct) },
  { key: "recent_pct", label: "Recent", width: 64, render: (g) => formatPct(g.recent_pct) },
  { key: "review_count", label: "Reviews", width: 88, render: (g) => formatNumber(g.review_count) },
  { key: "price_cents", label: "Price", width: 72, render: (g) => formatPrice(g.price_cents, g.currency) },
];

const ROWS_SHOWN = 10;

// Sorts games by a column. Names sort A to Z first; numbers sort biggest first. Games missing
// the number always go last, whichever way the sort runs.
export function sortGames(games: GameRow[], key: SortKey, descending: boolean): GameRow[] {
  return [...games].sort((a, b) => {
    const x = a[key];
    const y = b[key];
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1;
    const order = typeof x === "string" ? x.localeCompare(y as string) : (x as number) - (y as number);
    return descending ? -order : order;
  });
}

function defaultDescending(key: SortKey): boolean {
  return key !== "name";
}

interface HeaderCellProps {
  label: string;
  active: boolean;
  descending: boolean;
  onClick: () => void;
}

function HeaderCell({ label, active, descending, onClick }: HeaderCellProps) {
  const arrow = active ? (descending ? " ↓" : " ↑") : "";
  return (
    <button type="button" className={active ? "active" : undefined} onClick={onClick}>
      {label}
      {arrow}
    </button>
  );
}

export function GamesTable({ games }: { games: GameRow[] }) {
  const [sortKey, setSortKey] = useState<SortKey>("similarity_pct");
  const [descending, setDescending] = useState(true);
  const [showAll, setShowAll] = useState(false);

  const sortBy = (key: SortKey) => {
    if (key === sortKey) setDescending(!descending);
    else {
      setSortKey(key);
      setDescending(defaultDescending(key));
    }
  };
  const sorted = sortGames(games, sortKey, descending);
  const shown = showAll ? sorted : sorted.slice(0, ROWS_SHOWN);
  const sortLabel = sortKey === "name" ? "name" : COLUMNS.find((c) => c.key === sortKey)?.label.toLowerCase();

  return (
    <section className="card card-gap-100 table-card" aria-label="Games">
      <div className="label-row">
        <h2 className="body-strong">Games</h2>
        <p className="small muted">Sorted by {sortLabel} · click a column to sort</p>
      </div>
      <div className="table-row table-head small muted" role="row">
        <span className="col-rank">#</span>
        <span className="col-game">
          <HeaderCell label="Game" active={sortKey === "name"} descending={descending} onClick={() => sortBy("name")} />
        </span>
        {COLUMNS.map((col) => (
          <span key={col.key} className="num" style={{ width: col.width }}>
            <HeaderCell
              label={col.label}
              active={sortKey === col.key}
              descending={descending}
              onClick={() => sortBy(col.key)}
            />
          </span>
        ))}
      </div>
      {shown.map((game, i) => (
        <div className="table-row" role="row" key={game.app_id}>
          <span className="col-rank">{i + 1}</span>
          <span className="col-game">
            {game.name}
            {game.is_seed && <span className="picked">picked</span>}
          </span>
          {COLUMNS.map((col) => (
            <span
              key={col.key}
              className={col.strong ? "num small-strong" : "num muted"}
              style={{ width: col.width }}
            >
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
