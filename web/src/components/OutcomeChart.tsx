// How the similar games did: one dot per game, placed by its first-year reviews. The scale is
// logarithmic (0, 10, 100, 1k...) because a few hits get 100 times the reviews of most games.
import type { Comparable } from "../types";
import { formatAxis, formatNumber } from "../format";

const ROWS = 5;
const ROW_HEIGHT = 16;
const LABEL_HEIGHT = 18;
const MIN_GAP_PCT = 1.6; // Dots closer than this (in % of the width) go on different rows.

// The tick values for an axis that has to reach `max`: 0, then powers of 10 up to the first one
// at or above `max`. Always at least [0, 10].
export function axisTicks(max: number): number[] {
  const ticks = [0];
  for (let tick = 10; ; tick *= 10) {
    ticks.push(tick);
    if (tick >= max) return ticks;
  }
}

// Where a value sits across the chart, from 0 to 100 (%), on a log scale that ends at `top`.
export function logPosition(value: number, top: number): number {
  return (Math.log10(1 + Math.max(value, 0)) / Math.log10(1 + top)) * 100;
}

// Puts each dot on the first row where it doesn't touch the dot before it, so dots with
// similar numbers stack instead of hiding each other. Returns a row number per position.
export function stackRows(positions: number[]): number[] {
  const rowEnds: number[] = [];
  const order = positions.map((x, i) => ({ x, i })).sort((a, b) => a.x - b.x);
  const rows = new Array<number>(positions.length);
  for (const { x, i } of order) {
    let row = rowEnds.findIndex((end) => x - end >= MIN_GAP_PCT);
    if (row === -1) row = rowEnds.length < ROWS ? rowEnds.length : rowEnds.indexOf(Math.min(...rowEnds));
    rowEnds[row] = x;
    rows[i] = row;
  }
  return rows;
}

interface Marker {
  value: number;
  label: string;
}

interface OutcomeChartProps {
  games: Comparable[];
  median: number;
  // An extra line for the checked game, once it has a full first year.
  marker?: Marker;
}

export function OutcomeChart({ games, median, marker }: OutcomeChartProps) {
  const values = games.map((g) => g.year_one_reviews);
  const ticks = axisTicks(Math.max(...values, marker?.value ?? 0, 10));
  const top = ticks[ticks.length - 1];
  const positions = values.map((v) => logPosition(v, top));
  const rows = stackRows(positions);
  const lines: Marker[] = [{ value: median, label: `Median ${formatNumber(Math.round(median))}` }];
  if (marker) lines.push(marker);
  const dotsTop = lines.length * LABEL_HEIGHT + 8;
  return (
    <div
      className="outcome-chart"
      role="img"
      aria-label={`First-year reviews of ${games.length} similar games. Median ${formatNumber(Math.round(median))}.`}
    >
      <div className="outcome-plot" style={{ height: dotsTop + ROWS * ROW_HEIGHT }}>
        {lines.map((line, i) => {
          const left = logPosition(line.value, top);
          // Labels near the right edge sit on the line's left so they don't spill out.
          const side = left > 70 ? " outcome-line-flip" : "";
          return (
            <div key={line.label} className={`outcome-line${side}`} style={{ left: `${left}%` }}>
              <span className="outcome-line-label small" style={{ top: i * LABEL_HEIGHT }}>
                {line.label}
              </span>
            </div>
          );
        })}
        {games.map((game, i) => (
          <span
            key={game.app_id}
            className="outcome-dot"
            style={{ left: `${positions[i]}%`, top: dotsTop + rows[i] * ROW_HEIGHT }}
            title={`${game.name}: ${formatNumber(game.year_one_reviews)} reviews in year 1`}
          />
        ))}
      </div>
      <div className="outcome-axis small faint">
        {ticks.map((tick) => (
          <span key={tick} style={{ left: `${logPosition(tick, top)}%` }}>
            {formatAxis(tick)}
          </span>
        ))}
      </div>
    </div>
  );
}
