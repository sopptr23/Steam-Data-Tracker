// A rough guess at an upcoming game's launch-week reviews from its followers and its place in
// Steam's most-wishlisted list. It uses rules of thumb, not numbers learned from data, so it
// says which rules. New checks fold it into the forecast (ForecastCard shows the table); the
// card on its own is only for checks saved before that.
import { formatNumber } from "../format";
import type { Estimate } from "../types";
import { CardHead } from "./ui";

export const RULES =
  "Rough rules of thumb, not learned from data yet: 5 to 15 wishlists per follower, about 10% of wishlists buy in the launch week, and 1 review per 30 to 60 sales.";

// What an estimate starts from, like "Its followers" or "Games ranked #219 to #269".
export function describeBasis(e: Estimate): string {
  if (e.basis === "followers") return "Its followers";
  return `Games ranked #${formatNumber(e.rank_from)} to #${formatNumber(e.rank_to)} (median of ${formatNumber(e.neighbors)})`;
}

// The estimates as table rows: what each starts from, the wishlists it implies, and the reviews.
export function EstimateRows({ estimates }: { estimates: Estimate[] }) {
  return (
    <>
      <div className="table-row table-head small muted" role="row">
        <span className="col-game">Based on</span>
        <span className="num" style={{ width: 88 }}>
          Followers
        </span>
        <span className="num" style={{ width: 168 }}>
          Wishlists (rough)
        </span>
        <span className="num" style={{ width: 72 }}>
          Likely
        </span>
        <span className="num" style={{ width: 112 }}>
          Range
        </span>
      </div>
      {estimates.map((e) => (
        <div className="table-row" role="row" key={e.basis}>
          <span className="col-game">{describeBasis(e)}</span>
          <span className="num muted" style={{ width: 88 }}>
            {formatNumber(e.followers)}
          </span>
          <span className="num muted" style={{ width: 168 }}>
            {formatNumber(e.wishlists_low)} to {formatNumber(e.wishlists_high)}
          </span>
          <span className="num small-strong" style={{ width: 72 }}>
            {formatNumber(e.mid)}
          </span>
          <span className="num muted" style={{ width: 112 }}>
            {formatNumber(e.low)} to {formatNumber(e.high)}
          </span>
        </div>
      ))}
    </>
  );
}

// For a check saved before forecasts used followers: today's estimates, shown on their own.
export function EstimateCard({ estimates }: { estimates: Estimate[] }) {
  return (
    <section className="card card-gap-100 table-card" aria-label="Launch week estimate">
      <CardHead title="Launch week reviews, from followers and wishlist rank" subtitle={RULES} />
      <EstimateRows estimates={estimates} />
      <p className="small muted forecast-note">
        This check was saved before the forecast used followers and wishlist rank. Run it again to fold these into
        the forecast.
      </p>
    </section>
  );
}
