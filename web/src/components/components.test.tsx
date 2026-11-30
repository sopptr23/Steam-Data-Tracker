import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { GameRow } from "../types";
import { GamesTable, sortGames } from "./GamesTable";
import { LineChart, linePath } from "./LineChart";

function game(appId: number, overrides: Partial<GameRow> = {}): GameRow {
  return {
    app_id: appId,
    name: `Game ${appId}`,
    is_seed: false,
    similarity_pct: null,
    peak_players: null,
    rating_pct: null,
    recent_pct: null,
    review_count: null,
    price_cents: null,
    discount_pct: null,
    currency: "USD",
    owners_low: null,
    owners_high: null,
    playtime_median_minutes: null,
    release_date: null,
    ...overrides,
  };
}

describe("linePath", () => {
  it("puts the highest value at the top and the lowest at the bottom", () => {
    expect(linePath([10, 20], 100, 50)).toBe("M0.0 46.0 L100.0 4.0");
  });

  it("draws a flat line for one value or equal values", () => {
    expect(linePath([5, 5, 5], 100, 50)).toBe("M0.0 25.0 L50.0 25.0 L100.0 25.0");
    expect(linePath([7], 100, 50)).toBe("M0.0 25.0");
    expect(linePath([])).toBe("");
  });
});

describe("LineChart", () => {
  it("shows a message until there are two days of numbers", () => {
    render(<LineChart points={[{ date: "2026-11-28", players: 5 }]} emptyMessage="No daily numbers yet." />);
    expect(screen.getByText("No daily numbers yet.")).toBeTruthy();
  });

  it("labels the first and last day", () => {
    render(
      <LineChart
        points={[
          { date: "2026-10-30", players: 5 },
          { date: "2026-11-28", players: 9 },
        ]}
        emptyMessage=""
      />,
    );
    expect(screen.getByText("Oct 30")).toBeTruthy();
    expect(screen.getByText("Nov 28")).toBeTruthy();
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("ending at 9");
  });

  it("shows the highest and lowest values as a scale", () => {
    render(
      <LineChart
        points={[
          { date: "2026-10-30", players: 1200 },
          { date: "2026-11-15", players: 45000 },
          { date: "2026-11-28", players: 9000 },
        ]}
        emptyMessage=""
      />,
    );
    expect(screen.getByText("45,000")).toBeTruthy();
    expect(screen.getByText("1,200")).toBeTruthy();
  });
});

describe("sortGames", () => {
  const games = [game(1, { peak_players: 50 }), game(2, { peak_players: null }), game(3, { peak_players: 900 })];

  it("sorts numbers biggest first and keeps missing numbers last", () => {
    expect(sortGames(games, "peak_players", true).map((g) => g.app_id)).toEqual([3, 1, 2]);
    expect(sortGames(games, "peak_players", false).map((g) => g.app_id)).toEqual([1, 3, 2]);
  });

  it("sorts names A to Z", () => {
    const named = [game(1, { name: "Wildfrost" }), game(2, { name: "Balatro" })];
    expect(sortGames(named, "name", false).map((g) => g.name)).toEqual(["Balatro", "Wildfrost"]);
  });
});

describe("GamesTable", () => {
  const many = Array.from({ length: 12 }, (_, i) => game(i + 1, { similarity_pct: 90 - i, is_seed: i === 0 }));

  it("shows 10 rows, then all of them", async () => {
    render(<GamesTable games={many} />);
    expect(screen.getAllByRole("row")).toHaveLength(11); // Header plus 10 games.
    await userEvent.click(screen.getByRole("button", { name: "Show all 12" }));
    expect(screen.getAllByRole("row")).toHaveLength(13);
    expect(screen.getByText("picked")).toBeTruthy();
  });

  it("sorts when a column name is clicked", async () => {
    render(<GamesTable games={many} />);
    const firstGame = () => screen.getAllByRole("row")[1].textContent;
    expect(firstGame()).toContain("Game 1");
    await userEvent.click(screen.getByRole("button", { name: /Match/ }));
    expect(firstGame()).toContain("Game 12");
    expect(screen.getByText(/Sorted by match/)).toBeTruthy();
  });
});
