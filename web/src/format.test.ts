import { describe, expect, it } from "vitest";
import {
  changeTone,
  describeRating,
  dollarsToCents,
  formatAge,
  formatAxis,
  formatLongDate,
  formatMonth,
  formatMonths,
  formatShare,
  describeUpdated,
  formatChange,
  formatNumber,
  formatPct,
  formatPrice,
  formatShortDate,
  joinNames,
} from "./format";

describe("format", () => {
  it("formats numbers and missing values", () => {
    expect(formatNumber(210613)).toBe("210,613");
    expect(formatNumber(null)).toBe("n/a");
    expect(formatPct(87, 1)).toBe("87.0%");
    expect(formatPct(undefined)).toBe("n/a");
  });

  it("formats changes with a sign", () => {
    expect(formatChange(37.6)).toBe("+38%");
    expect(formatChange(-12.2)).toBe("-12%");
    expect(formatChange(0)).toBe("0%");
  });

  it("formats prices", () => {
    expect(formatPrice(2499, "USD")).toBe("$24.99");
    expect(formatPrice(0, "USD")).toBe("Free");
    expect(formatPrice(null)).toBe("n/a");
  });

  it("formats dates", () => {
    expect(formatShortDate("2026-11-28")).toBe("Nov 28");
    const today = new Date(2026, 10, 28);
    expect(describeUpdated("2026-11-28", today)).toBe("today");
    expect(describeUpdated("2026-11-27", today)).toBe("yesterday");
    expect(describeUpdated("2026-11-20", today)).toBe("Nov 20");
  });

  it("describes ratings", () => {
    expect(describeRating(97, 193720)).toBe("97% positive · 193,720 reviews");
    expect(describeRating(null, 8924)).toBe("8,924 reviews");
    expect(describeRating(null, null)).toBe("No reviews yet");
  });

  it("joins names", () => {
    expect(joinNames(["A"])).toBe("A");
    expect(joinNames(["A", "B", "C"])).toBe("A, B and C");
    expect(joinNames([])).toBe("");
  });
});

describe("changeTone", () => {
  it("is up, down, or empty for flat and missing changes", () => {
    expect(changeTone(12)).toBe("up");
    expect(changeTone(-3.6)).toBe("down");
    expect(changeTone(0.2)).toBe("");
    expect(changeTone(null)).toBe("");
  });

  it("formats dates, months and shares for checks", () => {
    expect(formatLongDate("2026-08-15")).toBe("Aug 15, 2026");
    expect(formatLongDate("2026-11-30T09:12:00+00:00")).toBe("Nov 30, 2026");
    expect(formatMonth("2027-03")).toBe("Mar 2027");
    expect(formatShare(0.224)).toBe("22%");
    expect(formatShare(null)).toBe("n/a");
    expect(formatMonths(1)).toBe("1 month");
    expect(formatMonths(3.46)).toBe("3.5 months");
    expect(formatAge(1)).toBe("1 day");
    expect(formatAge(12)).toBe("12 days");
    expect(formatAge(107)).toBe("3.5 months");
  });

  it("shortens axis numbers", () => {
    expect(formatAxis(0)).toBe("0");
    expect(formatAxis(100)).toBe("100");
    expect(formatAxis(1000)).toBe("1k");
    expect(formatAxis(1500)).toBe("1.5k");
    expect(formatAxis(1_000_000)).toBe("1M");
  });

  it("reads a typed price in dollars", () => {
    expect(dollarsToCents("")).toBeNull();
    expect(dollarsToCents("  ")).toBeNull();
    expect(dollarsToCents("14.99")).toBe(1499);
    expect(dollarsToCents("$5")).toBe(500);
    expect(dollarsToCents("0")).toBe(0);
    expect(dollarsToCents("1.999")).toBeNaN();
    expect(dollarsToCents("ten")).toBeNaN();
  });
});
