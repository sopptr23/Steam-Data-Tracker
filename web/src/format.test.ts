import { describe, expect, it } from "vitest";
import {
  changeTone,
  describeRating,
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
});
