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
