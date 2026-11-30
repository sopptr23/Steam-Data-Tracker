// A simple line chart drawn as an SVG, like the players chart in the design.
import type { SeriesPoint } from "../types";
import { formatNumber, formatShortDate } from "../format";

const WIDTH = 976;
const HEIGHT = 160;
const PADDING = 4; // Keeps the line's stroke from getting cut off at the top and bottom.

// Builds the SVG path for the values, stretched to fill the box. The lowest value sits at the
// bottom and the highest at the top. A single value draws a flat line across the middle.
export function linePath(values: number[], width = WIDTH, height = HEIGHT): string {
  if (values.length === 0) return "";
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const usable = height - 2 * PADDING;
  const step = values.length > 1 ? width / (values.length - 1) : 0;
  return values
    .map((value, i) => {
      const x = values.length > 1 ? i * step : 0;
      const y = high === low ? height / 2 : PADDING + usable - ((value - low) / span) * usable;
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

interface LineChartProps {
  points: SeriesPoint[];
  emptyMessage: string;
}

export function LineChart({ points, emptyMessage }: LineChartProps) {
  if (points.length < 2) return <div className="chart-empty">{emptyMessage}</div>;
  const values = points.map((p) => p.players);
  const first = points[0];
  const last = points[points.length - 1];
  return (
    <>
      <div className="chart-wrap">
        <svg
          className="chart"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`Peak players from ${formatShortDate(first.date)} to ${formatShortDate(last.date)}, ending at ${formatNumber(last.players)}`}
        >
          {/* Faint lines at the top and bottom, where the max and min labels sit. */}
          <line x1="0" x2={WIDTH} y1={PADDING} y2={PADDING} stroke="var(--border)" vectorEffect="non-scaling-stroke" />
          <line
            x1="0"
            x2={WIDTH}
            y1={HEIGHT - PADDING}
            y2={HEIGHT - PADDING}
            stroke="var(--border)"
            vectorEffect="non-scaling-stroke"
          />
          <path
            d={linePath(values)}
            fill="none"
            stroke="var(--text)"
            strokeWidth="2"
            strokeLinejoin="round"
            strokeLinecap="round"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        <span className="chart-label chart-max">{formatNumber(Math.max(...values))}</span>
        <span className="chart-label chart-min">{formatNumber(Math.min(...values))}</span>
      </div>
      <div className="label-row small faint">
        <span>{formatShortDate(first.date)}</span>
        <span>{formatShortDate(last.date)}</span>
      </div>
    </>
  );
}
