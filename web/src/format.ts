// Small helpers that turn numbers into the text the pages show.

export const MISSING = "n/a";

export function formatNumber(value: number | null | undefined): string {
  return value == null ? MISSING : value.toLocaleString("en-US");
}

export function formatPct(value: number | null | undefined, decimals = 0): string {
  return value == null ? MISSING : `${value.toFixed(decimals)}%`;
}

// Shows a change like "+6%" or "-12%".
export function formatChange(value: number | null | undefined): string {
  if (value == null) return MISSING;
  const rounded = Math.round(value);
  return `${rounded > 0 ? "+" : ""}${rounded}%`;
}

// "up" or "down" for coloring a change, or "" when it's flat or missing.
export function changeTone(value: number | null | undefined): string {
  if (value == null || Math.round(value) === 0) return "";
  return value > 0 ? "up" : "down";
}

export function formatPrice(cents: number | null | undefined, currency?: string | null): string {
  if (cents == null) return MISSING;
  if (cents === 0) return "Free";
  return new Intl.NumberFormat("en-US", { style: "currency", currency: currency || "USD" }).format(
    cents / 100,
  );
}

// Shows a date like "Nov 28". Dates from the API are plain YYYY-MM-DD days.
export function formatShortDate(isoDate: string): string {
  return new Date(`${isoDate}T00:00:00Z`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

// Says when a group was last saved: "today", "yesterday", or a date.
export function describeUpdated(isoDate: string, today: Date = new Date()): string {
  const day = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  const days = Math.round((day - Date.parse(`${isoDate}T00:00:00Z`)) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  return formatShortDate(isoDate);
}

// The line under a game's name, like "97% positive · 193,720 reviews".
export function describeRating(rating: number | null, reviews: number | null): string {
  if (!reviews) return "No reviews yet";
  const count = `${formatNumber(reviews)} reviews`;
  return rating == null ? count : `${rating}% positive · ${count}`;
}

// Joins names like "A, B and C".
export function joinNames(names: string[]): string {
  if (names.length <= 1) return names.join("");
  return `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

// Shows a date like "Aug 15, 2026".
export function formatLongDate(isoDate: string): string {
  return new Date(`${isoDate.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

// Shows a month like "2027-03" as "Mar 2027".
export function formatMonth(yearMonth: string): string {
  return new Date(`${yearMonth}-01T00:00:00Z`).toLocaleDateString("en-US", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

// Shows a share from 0 to 1 as a whole percent, like "22%".
export function formatShare(share: number | null | undefined): string {
  return share == null ? MISSING : `${Math.round(share * 100)}%`;
}

// Short numbers for chart axes: 0, 10, 100, 1k, 10k, 1.5M.
export function formatAxis(value: number): string {
  if (value >= 1_000_000) return `${Number((value / 1_000_000).toFixed(1))}M`;
  if (value >= 1_000) return `${Number((value / 1_000).toFixed(1))}k`;
  return String(Math.round(value));
}

// Plain words for how long a game has been out: days under a month ("12 days"), otherwise
// months ("3.5 months").
export function formatAge(days: number): string {
  if (days < 30) return `${days} ${days === 1 ? "day" : "days"}`;
  return formatMonths(days / (365.25 / 12));
}

// Plain words for a number of months, like "3.5 months" or "1 month".
export function formatMonths(months: number): string {
  const rounded = Math.round(months * 10) / 10;
  return `${rounded} ${rounded === 1 ? "month" : "months"}`;
}

// Turns a dollar amount typed in a form into cents. Empty means not given; anything that
// isn't a price gives NaN so the form can say so.
export function dollarsToCents(text: string): number | null {
  const trimmed = text.trim().replace(/^\$/, "");
  if (!trimmed) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(trimmed)) return Number.NaN;
  return Math.round(Number(trimmed) * 100);
}
