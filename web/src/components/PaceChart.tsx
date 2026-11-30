// A released game's reviews so far next to where similar games were at the same age. The shaded
// band is the middle half of the similar games, the dashed line their median, and the solid
// line the checked game. Reviews use a log scale, like the outcome chart.
import type { CurvePoint } from "../types";
import { formatAxis, formatMonths, formatNumber } from "../format";
import { axisTicks, logPosition } from "./OutcomeChart";

const WIDTH = 976;
const HEIGHT = 200;
const MONTHS = 12;
const MONTH_TICKS = [0, 3, 6, 9, 12];

const x = (month: number) => (month / MONTHS) * WIDTH;
const y = (value: number, top: number) => HEIGHT - (logPosition(value, top) / 100) * HEIGHT;

// The checked game's running total as (month, reviews) points: 0 at launch, the end of each
// full month, then today's total at its exact age.
export function targetPoints(byMonth: number[], ageMonths: number, reviews: number): [number, number][] {
  const age = Math.min(ageMonths, MONTHS);
  const points: [number, number][] = [[0, 0]];
  for (let month = 1; month <= Math.floor(age); month++) points.push([month, byMonth[month - 1]]);
  if (age > Math.floor(age)) points.push([age, reviews]);
  return points;
}

function path(points: [number, number][], top: number): string {
  return points.map(([m, v], i) => `${i === 0 ? "M" : "L"}${x(m).toFixed(1)} ${y(v, top).toFixed(1)}`).join(" ");
}

interface PaceChartProps {
  curve: CurvePoint[];
  byMonth: number[];
  ageMonths: number;
  reviews: number;
}

export function PaceChart({ curve, byMonth, ageMonths, reviews }: PaceChartProps) {
  const mine = targetPoints(byMonth, ageMonths, reviews);
  const ticks = axisTicks(Math.max(reviews, ...curve.map((p) => p.p75), 10));
  const top = ticks[ticks.length - 1];
  const upper: [number, number][] = [[0, 0], ...curve.map((p): [number, number] => [p.month, p.p75])];
  const lower: [number, number][] = [[0, 0], ...curve.map((p): [number, number] => [p.month, p.p25])];
  const band = `${path(upper, top)} ${path([...lower].reverse(), top).replace(/^M/, "L")} Z`;
  const median: [number, number][] = [[0, 0], ...curve.map((p): [number, number] => [p.month, p.median])];
  return (
    <div className="pace-chart">
      <div className="pace-plot">
        <svg
          className="chart"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${formatNumber(reviews)} reviews after ${formatMonths(ageMonths)}, next to similar games over their first year`}
          style={{ height: HEIGHT }}
        >
          {ticks.map((tick) => (
            <line
              key={tick}
              x1="0"
              x2={WIDTH}
              y1={y(tick, top)}
              y2={y(tick, top)}
              stroke="var(--border)"
              vectorEffect="non-scaling-stroke"
            />
          ))}
          <path d={band} fill="var(--bg-neutral)" stroke="none" />
          <path
            d={path(median, top)}
            fill="none"
            stroke="var(--text-2)"
            strokeWidth="1.5"
            strokeDasharray="6 4"
            vectorEffect="non-scaling-stroke"
          />
          <path
            d={path(mine, top)}
            fill="none"
            stroke="var(--text)"
            strokeWidth="2.5"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        {ticks.map((tick) => (
          <span key={tick} className="pace-y small faint" style={{ top: y(tick, top) }}>
            {formatAxis(tick)}
          </span>
        ))}
      </div>
      <div className="pace-x small faint">
        {MONTH_TICKS.map((month) => (
          <span key={month} style={{ left: `${(month / MONTHS) * 100}%` }}>
            {month === 0 ? "Launch" : `${month} mo`}
          </span>
        ))}
      </div>
      <p className="small muted pace-key">
        <span className="key-solid" aria-hidden="true" /> This game
        <span className="key-dashed" aria-hidden="true" /> Median of similar games
        <span className="key-band" aria-hidden="true" /> Middle half of similar games
      </p>
    </div>
  );
}
