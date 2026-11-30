import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Comparable } from "../types";
import { ComparablesTable, sortComparables } from "./ComparablesTable";
import { OutcomeChart, axisTicks, logPosition, stackRows } from "./OutcomeChart";
import { targetPoints } from "./PaceChart";

function comparable(appId: number, overrides: Partial<Comparable> = {}): Comparable {
  return {
    app_id: appId,
    name: `Game ${appId}`,
    similarity_pct: 80,
    launch_date: "2024-01-15",
    price_cents: 999,
    rating_pct: 90,
    review_count: 1000,
    year_one_reviews: 100,
    reviews_by_month: Array(12).fill(100),
    ...overrides,
  };
}

describe("outcome chart helpers", () => {
  it("makes log ticks that reach the biggest value", () => {
    expect(axisTicks(0)).toEqual([0, 10]);
    expect(axisTicks(10)).toEqual([0, 10]);
    expect(axisTicks(1500)).toEqual([0, 10, 100, 1000, 10000]);
  });

  it("places values on a log scale", () => {
    expect(logPosition(0, 1000)).toBe(0);
    expect(logPosition(1000, 1000)).toBe(100);
    expect(logPosition(-5, 1000)).toBe(0);
    // 30 is about halfway to 1,000 on a log scale.
    expect(logPosition(30, 1000)).toBeGreaterThan(45);
    expect(logPosition(30, 1000)).toBeLessThan(55);
  });

  it("stacks dots that would touch onto separate rows", () => {
    expect(stackRows([10, 10.5, 50, 11])).toEqual([0, 1, 0, 2]);
    expect(stackRows([])).toEqual([]);
  });

  it("draws a dot per game and labels the median", () => {
    render(<OutcomeChart games={[comparable(1), comparable(2, { year_one_reviews: 5000 })]} median={2550} />);
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("2 similar games");
    expect(screen.getByText("Median 2,550")).toBeTruthy();
    expect(screen.getByTitle("Game 2: 5,000 reviews in year 1")).toBeTruthy();
    expect(screen.getByText("10k")).toBeTruthy(); // The axis reaches past the biggest game.
  });
});

describe("pace chart", () => {
  it("starts at launch, then each full month, then today", () => {
    const byMonth = [40, 80, 120, 121, ...Array(8).fill(121)];
    expect(targetPoints(byMonth, 3.5, 121)).toEqual([
      [0, 0],
      [1, 40],
      [2, 80],
      [3, 120],
      [3.5, 121],
    ]);
    expect(targetPoints(byMonth, 2, 80)).toEqual([
      [0, 0],
      [1, 40],
      [2, 80],
    ]);
    expect(targetPoints(byMonth, 30, 121)).toHaveLength(13); // Stops at 12 months.
  });
});

describe("similar games table", () => {
  const games = [
    comparable(1, { name: "Bravo", year_one_reviews: 50, similarity_pct: 90 }),
    comparable(2, { name: "Alpha", year_one_reviews: 900, similarity_pct: 70, price_cents: null }),
    comparable(3, { name: "Charlie", year_one_reviews: 300, similarity_pct: 80, launch_date: null }),
  ];

  it("sorts by any column, missing values last", () => {
    expect(sortComparables(games, "year_one_reviews", true).map((g) => g.app_id)).toEqual([2, 3, 1]);
    expect(sortComparables(games, "name", false).map((g) => g.name)).toEqual(["Alpha", "Bravo", "Charlie"]);
    expect(sortComparables(games, "launch_date", true).map((g) => g.app_id).at(-1)).toBe(3);
  });

  it("starts sorted by match, sorts on click, and links to Steam", async () => {
    render(<ComparablesTable games={games} />);
    const names = () => screen.getAllByRole("link").map((a) => a.textContent);
    expect(names()).toEqual(["Bravo", "Charlie", "Alpha"]);
    expect(screen.getByRole("link", { name: "Bravo" }).getAttribute("href")).toBe("https://store.steampowered.com/app/1");
    expect(screen.getByText("Free")).toBeTruthy();

    await userEvent.click(screen.getByRole("button", { name: "Year 1 reviews" }));
    expect(names()).toEqual(["Alpha", "Charlie", "Bravo"]);
    expect(screen.getByText(/Sorted by year 1 reviews/)).toBeTruthy();
  });
});
