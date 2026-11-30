// How much attention a Steam game gets: its followers and its place in Steam's most-wishlisted
// list. Steam doesn't publish wishlist counts; followers move closely with them.
import { formatNumber } from "../format";
import type { Attention } from "../types";

// The top share of the most-wishlisted list, as a whole percent (at least 1).
export function topPercent(rank: number, outOf: number): number {
  return Math.max(1, Math.ceil((rank / outOf) * 100));
}

// One line, like "9,877 followers (+312 in a week) · #244 of 5,377 most wishlisted (top 5%)".
export function describeAttention(a: Attention): string {
  const parts: string[] = [];
  if (a.followers != null) {
    const gain = a.followers_week_ago != null ? a.followers - a.followers_week_ago : null;
    const week = gain != null ? ` (${gain >= 0 ? "+" : ""}${formatNumber(gain)} in a week)` : "";
    parts.push(`${formatNumber(a.followers)} followers${week}`);
  }
  if (a.wishlist_rank != null && a.wishlist_out_of != null) {
    const top = topPercent(a.wishlist_rank, a.wishlist_out_of);
    parts.push(`#${formatNumber(a.wishlist_rank)} of ${formatNumber(a.wishlist_out_of)} most wishlisted (top ${top}%)`);
  }
  return parts.join(" · ");
}

export const HYPE_TOP_PERCENT = 10;

// A warning for an upcoming game near the top of the wishlist list, where numbers from typical
// games with the same tags likely undersell it. Null when it doesn't apply.
export function hypeNote(a: Attention | null, launched: boolean): string | null {
  if (launched || !a || a.wishlist_rank == null || a.wishlist_out_of == null) return null;
  const top = topPercent(a.wishlist_rank, a.wishlist_out_of);
  if (top > HYPE_TOP_PERCENT) return null;
  return `This game is in the top ${top}% of Steam's most-wishlisted list. The numbers below come from typical games with the same tags, and most of those got little attention, so they likely undersell it. Followers and wishlist rank aren't part of the forecast yet: that needs a few months of recorded upcoming games launching first.`;
}
