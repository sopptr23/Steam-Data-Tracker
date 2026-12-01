// Shapes of the data the Python API sends back. They match api/main.py and
// collector/dashboard.py, so keep them in sync when those change.

export interface GroupCard {
  slug: string;
  name: string;
  game_count: number;
  seed_names: string[];
  top_tags: string[];
}

export interface GameSummary {
  app_id: number;
  name: string;
  price_cents: number | null;
  discount_pct: number | null;
  currency: string | null;
  rating_pct: number | null;
  review_count: number | null;
}

export interface GameRow {
  app_id: number;
  name: string;
  is_seed: boolean;
  similarity_pct: number | null;
  peak_players: number | null;
  rating_pct: number | null;
  recent_pct: number | null;
  review_count: number | null;
  price_cents: number | null;
  discount_pct: number | null;
  currency: string | null;
  owners_low: number | null;
  owners_high: number | null;
  playtime_median_minutes: number | null;
  release_date: string | null;
}

export interface GroupStats {
  peak_players: number | null;
  peak_change_pct: number | null;
  avg_rating_pct: number | null;
  games_tracked: number;
  seeds: number;
  avg_price_cents: number | null;
  on_sale: number;
}

export interface Phrase {
  text: string;
  reviews: number;
}

export interface Mover {
  app_id: number;
  name: string;
  peak: number;
  change_pct: number;
}

export interface SeriesPoint {
  date: string;
  players: number;
}

export interface GroupPage {
  slug: string;
  name: string;
  updated_on: string;
  max_games: number;
  required_tag_ids: number[];
  excluded_tag_ids: number[];
  seeds: { app_id: number; name: string }[];
  stats: GroupStats;
  players_series: SeriesPoint[];
  likes: Phrase[];
  dislikes: Phrase[];
  review_count: number;
  movers: Mover[];
  top_tags: string[];
  games: GameRow[];
  // What the background collecting is doing for this group right now: "waiting", a step name
  // ("ratings", "prices", "players", "steamspy", "details", "reviews"), or null when idle.
  refreshing: string | null;
}

export interface SaveGroupRequest {
  name: string;
  seed_app_ids: number[];
  slug?: string;
}

// Checks: a Steam game or a game idea compared with similar past games. These match
// collector/comparables.py, collector/outcomes.py and collector/checks.py.

export interface SteamTag {
  tag_id: number;
  name: string;
}

export type CheckKind = "steam_game" | "concept";
export type CheckStatus = "running" | "done" | "failed";

export interface CheckRow {
  check_id: number;
  kind: CheckKind;
  name: string;
  status: CheckStatus;
  created_at: string;
  median: number | null;
  count: number | null;
  share_over_1000: number | null;
}

export interface OutcomeSummary {
  count: number;
  median: number;
  p25: number;
  p75: number;
  // [threshold, share from 0 to 1] pairs, like [1000, 0.22].
  share_over: [number, number][];
}

export interface CurvePoint {
  month: number;
  p25: number;
  median: number;
  p75: number;
}

export interface Pace {
  age_months: number;
  reviews: number;
  ahead_of_pct: number;
  similar_start: OutcomeSummary | null;
  curve: CurvePoint[];
}

export interface CheckTarget {
  name: string;
  app_id: number | null;
  tags: string[];
  price_cents: number | null;
  price_band: string;
  launch_date: string | null;
  age_months: number | null;
  age_days: number | null;
  reviews_so_far: number | null;
  // Running total of reviews by the end of months 1 to 12, for a game that's out.
  reviews_by_month: number[] | null;
  // Followers and wishlist rank when the check ran (Steam games only).
  followers?: number | null;
  wishlist_rank?: number | null;
  wishlist_out_of?: number | null;
}

export interface Comparable {
  app_id: number;
  name: string;
  similarity_pct: number;
  launch_date: string | null;
  price_cents: number | null;
  rating_pct: number | null;
  review_count: number | null;
  year_one_reviews: number;
  reviews_by_month: number[];
}

export interface Forecast {
  month: number;
  low: number;
  mid: number;
  high: number;
  // "growth": this game's reviews so far, grown like similar games grew. "followers": a
  // launch-week guess from followers and wishlist rank, grown like similar games grew.
  // "similar games": what similar games had at that point.
  method: "growth" | "followers" | "similar games";
  // The day the forecast can be checked, or null until the game has a launch date.
  due_date: string | null;
}

export interface Actual {
  month: number;
  reviews: number | null;
  due_date: string;
}

export interface Actuals {
  launch_date: string | null;
  actuals: Actual[];
}

export interface CheckResult {
  target: CheckTarget;
  // Missing on checks saved before forecasts existed.
  forecast?: Forecast[];
  summary: OutcomeSummary | null;
  pace: Pace | null;
  comparables: Comparable[];
  search_tags: string[];
  candidates_checked: number;
  // Games matching less than this % by tags were left out.
  min_similarity_pct: number;
  // The middle match % of the similar games. Low means the comparison is loose.
  similarity_median: number | null;
  same_price_band: boolean;
  checked_on: string;
  // The launch-week guess the forecast starts from, for a game not out yet. Missing on checks
  // saved before it existed, null when there were no followers or rank to go on.
  launch_week?: LaunchWeek | null;
}

export interface LaunchWeek {
  low: number;
  mid: number;
  high: number;
  // Month 1 is the launch week times this.
  first_month_per_week: number;
  // Whose growth after month 1 was used: the similar games, or every saved game when the
  // similar games were too few. Missing on checks saved before this existed.
  growth_from?: "similar games" | "all saved games";
  // The estimates it was put together from.
  estimates: Estimate[];
}

export interface CheckRequest {
  app_id?: number;
  name?: string;
  tag_ids?: number[];
  price_cents?: number;
  release_month?: string;
  same_price_band?: boolean;
}

export interface Check {
  check_id: number;
  kind: CheckKind;
  name: string;
  app_id: number | null;
  inputs: CheckRequest;
  status: CheckStatus;
  result: CheckResult | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  // The current step while it runs, like "Getting first-year reviews for 12 of 50 games".
  progress: string | null;
  // The newest followers and wishlist rank, which keep changing after the check ran.
  attention?: Attention | null;
  // Launch-week review guesses from followers and wishlist rank (Steam games only).
  estimates?: Estimate[];
}

export interface Estimate {
  basis: "followers" | "wishlist rank";
  followers: number;
  wishlists_low: number;
  wishlists_high: number;
  low: number;
  mid: number;
  high: number;
  rank_from: number | null;
  rank_to: number | null;
  neighbors: number | null;
}

export interface Attention {
  followers: number | null;
  followers_on: string | null;
  followers_week_ago: number | null;
  wishlist_rank: number | null;
  wishlist_out_of: number | null;
  rank_on: string | null;
}

export interface JobStatus {
  running: boolean;
  steps: string[];
  catalog_games: number;
  catalog_ready: boolean;
}
