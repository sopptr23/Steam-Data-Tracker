// What a check expects a game's running review total to be 1, 3, 6 and 12 months after launch.
// The forecast is saved with the check. For a Steam game, opening the check later reads its real
// totals so far and shows them next to each forecast, so the check can be scored. For a game not
// out yet, the forecast starts from a launch-week guess (followers and wishlist rank), and the
// card shows how that guess was worked out.
import { api } from "../api";
import { formatLongDate, formatNumber } from "../format";
import type { Actual, Check, Forecast, LaunchWeek } from "../types";
import { useLoad } from "../useLoad";
import { EstimateRows, RULES } from "./EstimateCard";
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
  if (forecasts.some((f) => f.method === "followers")) {
    return "Running review totals after launch. The launch week comes from its followers and wishlist rank; after that, it grows the way similar games grew after their first month.";
  }
  if (check.kind === "concept") return "Running review totals after launch, from what similar games had at each point.";
  return "Running review totals after launch, from what similar games had at each point. Real numbers show up here once it's out.";
}

function describeRange(check: Check, usesFollowers: boolean): string {
  if (usesFollowers) {
    return "The low end pairs a low launch week with slow growth, and the high end a high launch week with fast growth.";
  }
  if (check.app_id == null) {
    return "The range is where the middle half of similar games point. An idea has no Steam page, so there's nothing to score it against later.";
  }
  return "The range is where the middle half of similar games point.";
}

// True when today's estimates include one the saved forecast didn't have, like a wishlist rank
// estimate that needed nearby games' followers first.
export function hasNewerEstimates(check: Check, launchWeek: LaunchWeek): boolean {
  const saved = new Set(launchWeek.estimates.map((e) => e.basis));
  return (check.estimates ?? []).some((e) => !saved.has(e.basis));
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

// The first row when the forecast starts from followers: the launch week itself. Steam's review
// graph only goes by month for most games, so this row isn't scored.
function LaunchWeekRow({ week, showActual }: { week: LaunchWeek; showActual: boolean }) {
  return (
    <div className="table-row" role="row">
      <span className="col-game">Launch week</span>
      <span className="num small-strong" style={{ width: 88 }}>
        {formatNumber(week.mid)}
      </span>
      <span className="num muted" style={{ width: 144 }}>
        {formatNumber(week.low)} to {formatNumber(week.high)}
      </span>
      {showActual && (
        <span className="num muted" style={{ width: 168 }}>
          Not scored
        </span>
      )}
    </div>
  );
}

function LaunchWeekBasis({ week }: { week: LaunchWeek }) {
  const both = week.estimates.length > 1 ? " The two are combined by averaging on a log scale." : "";
  const borrowed =
    week.growth_from === "all saved games"
      ? " Too few similar games had reviews to measure growth from, so the months after use every saved game's growth instead."
      : "";
  return (
    <>
      <h3 className="small-strong forecast-sub">How the launch week was worked out</h3>
      <p className="small muted">
        {RULES}
        {both} Month 1 is {week.first_month_per_week} times the launch week, which is what recent games on Steam
        got.{borrowed}
      </p>
      <EstimateRows estimates={week.estimates} />
    </>
  );
}

interface CardProps {
  check: Check;
  forecasts: Forecast[];
  launchWeek?: LaunchWeek | null;
}

export function ForecastCard({ check, forecasts, launchWeek }: CardProps) {
  const isGame = check.app_id != null;
  const real = useLoad(
    () => (isGame ? api.actuals(check.check_id) : Promise.resolve({ launch_date: null, actuals: [] })),
    `actuals-${check.check_id}`,
  );
  const byMonth = new Map((real.data?.actuals ?? []).map((a) => [a.month, a]));
  const week = forecasts.some((f) => f.method === "followers") ? launchWeek : null;
  const saved = isGame ? " Saved with this check, so it can be scored as each date passes." : "";
  const newer = week && hasNewerEstimates(check, week) ? " Newer follower data is in; run the check again to use it." : "";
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
      {week && <LaunchWeekRow week={week} showActual={isGame} />}
      {forecasts.map((forecast) => (
        <ForecastRow key={forecast.month} forecast={forecast} actual={byMonth.get(forecast.month)} showActual={isGame} />
      ))}
      <p className="small muted forecast-note">
        {describeRange(check, Boolean(week))}
        {saved}
        {newer}
        {real.error && ` Couldn't read the game's reviews right now: ${real.error}`}
      </p>
      {week && <LaunchWeekBasis week={week} />}
    </section>
  );
}
