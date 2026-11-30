// What a check expects a game's running review total to be 1, 3, 6 and 12 months after launch.
// The forecast is saved with the check. For a Steam game, opening the check later reads its real
// totals so far and shows them next to each forecast, so the check can be scored.
import { api } from "../api";
import { formatLongDate, formatNumber } from "../format";
import type { Actual, Check, Forecast } from "../types";
import { useLoad } from "../useLoad";
import { CardHead } from "./ui";

// How an actual total compares with a forecast's range.
export function scoreForecast(actual: number, forecast: Forecast): string {
  if (actual < forecast.low) return "below range";
  if (actual > forecast.high) return "above range";
  return "in range";
}

function describeMethod(check: Check, forecasts: Forecast[]): string {
  if (forecasts.some((f) => f.method === "growth")) {
    return "Running review totals, from this game's reviews so far grown the way similar games grew from the same age.";
  }
  if (check.kind === "concept") return "Running review totals after launch, from what similar games had at each point.";
  return "Running review totals after launch, from what similar games had at each point. Real numbers show up here once it's out.";
}

const monthsLabel = (month: number) => `${month} ${month === 1 ? "month" : "months"} after launch`;

interface RowProps {
  forecast: Forecast;
  actual: Actual | undefined;
  showActual: boolean;
}

function ForecastRow({ forecast, actual, showActual }: RowProps) {
  const due = forecast.due_date ?? actual?.due_date ?? null;
  let result = "After launch";
  if (actual?.reviews != null) result = `${formatNumber(actual.reviews)} · ${scoreForecast(actual.reviews, forecast)}`;
  else if (due) result = `Due ${formatLongDate(due)}`;
  return (
    <div className="table-row" role="row">
      <span className="col-game">
        {monthsLabel(forecast.month)}
        {due && <span className="small muted block">{formatLongDate(due)}</span>}
      </span>
      <span className="num small-strong" style={{ width: 88 }}>
        {formatNumber(forecast.mid)}
      </span>
      <span className="num muted" style={{ width: 144 }}>
        {formatNumber(forecast.low)} to {formatNumber(forecast.high)}
      </span>
      {showActual && (
        <span className="num" style={{ width: 168 }}>
          {result}
        </span>
      )}
    </div>
  );
}

export function ForecastCard({ check, forecasts }: { check: Check; forecasts: Forecast[] }) {
  const isGame = check.app_id != null;
  const real = useLoad(
    () => (isGame ? api.actuals(check.check_id) : Promise.resolve({ launch_date: null, actuals: [] })),
    `actuals-${check.check_id}`,
  );
  const byMonth = new Map((real.data?.actuals ?? []).map((a) => [a.month, a]));
  return (
    <section className="card card-gap-100 table-card" aria-label="Forecast">
      <CardHead title="Forecast" subtitle={describeMethod(check, forecasts)} />
      <div className="table-row table-head small muted" role="row">
        <span className="col-game">When</span>
        <span className="num" style={{ width: 88 }}>
          Likely
        </span>
        <span className="num" style={{ width: 144 }}>
          Range
        </span>
        {isGame && (
          <span className="num" style={{ width: 168 }}>
            Actual
          </span>
        )}
      </div>
      {forecasts.map((forecast) => (
        <ForecastRow key={forecast.month} forecast={forecast} actual={byMonth.get(forecast.month)} showActual={isGame} />
      ))}
      <p className="small muted forecast-note">
        {isGame
          ? "The range is where the middle half of similar games point. Saved with this check, so it can be scored as each date passes."
          : "The range is where the middle half of similar games point. An idea has no Steam page, so there's nothing to score it against later."}
        {real.error && ` Couldn't read the game's reviews right now: ${real.error}`}
      </p>
    </section>
  );
}
