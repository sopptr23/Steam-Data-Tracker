import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import type { Check, CheckResult, CheckRow, Comparable } from "../types";
import { describeAttention, hypeNote, topPercent } from "../components/Attention";
import { scoreForecast } from "../components/ForecastCard";
import { CHECK_POLL_MS, describePace, matchNote } from "./CheckPage";
import { describeCheck } from "./ChecksPage";
import { ideaProblem, matchTags } from "./NewCheckPage";

// A fake API: maps "METHOD path" to a JSON answer, and remembers every request.
function fakeApi(routes: Record<string, unknown>) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      const key = Object.keys(routes).find(
        (k) => k === `${method} ${url}` || (k.endsWith("*") && `${method} ${url}`.startsWith(k.slice(0, -1))),
      );
      if (!key) return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
      if (method === "DELETE") return new Response(null, { status: 204 });
      return new Response(JSON.stringify(routes[key]), { status: method === "POST" ? 201 : 200 });
    }),
  );
  return calls;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppRoutes />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function comparable(appId: number, yearOne: number): Comparable {
  return {
    app_id: appId,
    name: `Game ${appId}`,
    similarity_pct: 80,
    launch_date: "2024-01-15",
    price_cents: 1499,
    rating_pct: 90,
    review_count: yearOne * 2,
    year_one_reviews: yearOne,
    reviews_by_month: Array(12).fill(yearOne),
  };
}

const ideaResult: CheckResult = {
  target: {
    name: "Co-op heist",
    app_id: null,
    tags: ["Roguelike", "Co-op"],
    price_cents: 1499,
    price_band: "10_to_20",
    launch_date: null,
    age_months: null,
    age_days: null,
    reviews_so_far: null,
    reviews_by_month: null,
  },
  forecast: [
    { month: 1, low: 5, mid: 12, high: 30, method: "similar games", due_date: null },
    { month: 12, low: 40, mid: 340, high: 1200, method: "similar games", due_date: null },
  ],
  summary: { count: 3, median: 340, p25: 40, p75: 1200, share_over: [[100, 0.67], [1000, 0.33], [10000, 0]] },
  pace: null,
  comparables: [comparable(1, 40), comparable(2, 340), comparable(3, 1200)],
  search_tags: ["Roguelike", "Co-op"],
  candidates_checked: 212,
  min_similarity_pct: 50,
  similarity_median: 52.4,
  same_price_band: false,
  checked_on: "2026-11-30",
};

const ideaCheck: Check = {
  check_id: 7,
  kind: "concept",
  name: "Co-op heist",
  app_id: null,
  inputs: { tag_ids: [1, 2], price_cents: 1499, release_month: "2027-03" },
  status: "done",
  result: ideaResult,
  error: null,
  created_at: "2026-11-30T10:00:00+00:00",
  finished_at: "2026-11-30T10:02:00+00:00",
  progress: null,
};

describe("Checks list", () => {
  it("lists past checks with their headline numbers", async () => {
    const rows: CheckRow[] = [
      { check_id: 7, kind: "concept", name: "Co-op heist", status: "done", created_at: "2026-11-30T10:00:00+00:00", median: 340, count: 3, share_over_1000: 0.33 },
      { check_id: 8, kind: "steam_game", name: "Balatro", status: "running", created_at: "2026-11-30T11:00:00+00:00", median: null, count: null, share_over_1000: null },
    ];
    fakeApi({ "GET /api/checks": rows });
    renderAt("/checks");
    const row = await screen.findByRole("link", { name: /Co-op heist/ });
    expect(row.getAttribute("href")).toBe("/checks/7");
    expect(row.textContent).toContain("Game idea · Nov 30, 2026 · median 340 first-year reviews · 33% got 1,000+");
    expect(screen.getByRole("link", { name: /Balatro/ }).textContent).toContain("Steam game · Nov 30, 2026 · running");
    expect(document.title).toBe("Checks · Steam Data Tracker");
  });

  it("says when there are no checks", async () => {
    fakeApi({ "GET /api/checks": [] });
    renderAt("/checks");
    expect(await screen.findByText("No checks yet.")).toBeTruthy();
  });

  it("describes failed and empty checks", () => {
    const base: CheckRow = { check_id: 1, kind: "concept", name: "x", status: "failed", created_at: "2026-11-30", median: null, count: null, share_over_1000: null };
    expect(describeCheck(base)).toContain("didn't finish");
    expect(describeCheck({ ...base, status: "done" })).toContain("no similar games found");
  });

  it("is linked from the groups page", async () => {
    fakeApi({ "GET /api/groups": [] });
    renderAt("/");
    expect(screen.getByRole("link", { name: /Check a game or idea/ }).getAttribute("href")).toBe("/checks");
  });
});

describe("New check page", () => {
  const tags = [
    { tag_id: 1, name: "Co-op" },
    { tag_id: 2, name: "Roguelike" },
    { tag_id: 3, name: "Roguelite" },
  ];

  it("matches tags by name, leaving out picked ones", () => {
    expect(matchTags(tags, "rogue", new Set([3])).map((t) => t.name)).toEqual(["Roguelike"]);
    expect(matchTags(tags, "  ", new Set())).toEqual([]);
  });

  it("explains what's missing before an idea can run", () => {
    expect(ideaProblem(1, "")).toBe("Pick at least 2 tags.");
    expect(ideaProblem(2, "abc")).toContain("14.99");
    expect(ideaProblem(2, "2000")).toContain("14.99"); // Over $1,000.
    expect(ideaProblem(2, "")).toBeNull();
  });

  it("checks a game idea from its tags and price", async () => {
    const calls = fakeApi({ "GET /api/tags": tags, "POST /api/checks": { check_id: 9 }, "GET /api/checks/9": { ...ideaCheck, check_id: 9 } });
    renderAt("/checks/new?tab=idea");
    const run = screen.getByRole("button", { name: "Run check" });
    expect((run as HTMLButtonElement).disabled).toBe(true);

    const search = screen.getByRole("searchbox", { name: "Search Steam tags" });
    await userEvent.type(search, "rogue");
    await userEvent.click((await screen.findAllByRole("button", { name: "Add" }))[0]);
    await userEvent.type(search, "co-op");
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    expect(screen.getByText("1. Roguelike")).toBeTruthy();
    expect(screen.getByText("2. Co-op")).toBeTruthy();

    await userEvent.type(screen.getByLabelText("Price in US dollars"), "14.99");
    await userEvent.click(screen.getByRole("checkbox", { name: /Same price range only/ }));
    await userEvent.click(run);

    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ tag_ids: [2, 1], price_cents: 1499, same_price_band: true });
    expect(await screen.findByRole("heading", { name: "Co-op heist" })).toBeTruthy();
  });

  it("checks a Steam game picked from search", async () => {
    const calls = fakeApi({
      "GET /api/search*": [{ app_id: 5, name: "Balatro", price_cents: 1499, discount_pct: 0, currency: "USD", rating_pct: 97, review_count: 1000 }],
      "POST /api/checks": { check_id: 9 },
      "GET /api/checks/9": { ...ideaCheck, check_id: 9, status: "running", result: null, progress: "Finding similar games" },
    });
    renderAt("/checks/new");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Steam for a game" }), "bala");
    await userEvent.click(await screen.findByRole("button", { name: "Check" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ app_id: 5, same_price_band: false }));
    expect((await screen.findByRole("status")).textContent).toContain("Finding similar games");
  });

  it("shows why a check couldn't start", async () => {
    fakeApi({ "GET /api/search*": [{ app_id: 5, name: "Some DLC", price_cents: null, discount_pct: null, currency: null, rating_pct: null, review_count: null }] });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") return new Response(JSON.stringify({ detail: "That isn't a full game." }), { status: 422 });
        return new Response(JSON.stringify(url.startsWith("/api/search") ? [{ app_id: 5, name: "Some DLC" }] : []), { status: 200 });
      }),
    );
    renderAt("/checks/new");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search Steam for a game" }), "dlc");
    await userEvent.click(await screen.findByRole("button", { name: "Check" }));
    expect((await screen.findByRole("alert")).textContent).toContain("That isn't a full game.");
  });
});

describe("Check page", () => {
  it("shows how similar games did for an idea", async () => {
    fakeApi({ "GET /api/checks/7": ideaCheck });
    renderAt("/checks/7");
    expect(await screen.findByRole("heading", { name: "Co-op heist" })).toBeTruthy();
    expect(screen.getByText("Game idea · $14.99 · planned for Mar 2027")).toBeTruthy();
    expect(screen.getByText("Median first-year reviews").nextElementSibling?.textContent).toBe("340");
    expect(screen.getByText("Middle half: 40 to 1,200")).toBeTruthy();
    expect(screen.getByText("Got 1,000+ reviews").nextElementSibling?.textContent).toBe("33%");
    expect(screen.getByText(/match at least 50% by Steam tags, out of 212 found by searching for Roguelike and Co-op/)).toBeTruthy();
    expect(screen.getByText("Only 3 close games turned up, so these numbers can swing a lot.")).toBeTruthy();
    expect(screen.getByText(/Only tags and price are used/)).toBeTruthy();
    expect(screen.getByText(/The middle match is 52% by tags. That's a loose match/)).toBeTruthy();
    expect(screen.queryByText("Reviews so far")).toBeNull(); // No pace for an idea.
    expect(screen.getByRole("tab", { name: "Similar games (3)" })).toBeTruthy();
    expect(document.title).toBe("Co-op heist · Steam Data Tracker");
  });

  it("compares a released game's reviews so far", async () => {
    const curve = Array.from({ length: 12 }, (_, i) => ({ month: i + 1, p25: 10, median: 100, p75: 1000 }));
    const released: Check = {
      ...ideaCheck,
      kind: "steam_game",
      name: "New Game",
      app_id: 5,
      inputs: { app_id: 5 },
      result: {
        ...ideaResult,
        target: { ...ideaResult.target, name: "New Game", app_id: 5, launch_date: "2026-08-15", age_months: 3.5, age_days: 107, reviews_so_far: 121, reviews_by_month: [40, 80, 120, 121, ...Array(8).fill(121)] },
        pace: { age_months: 3.5, reviews: 121, ahead_of_pct: 64, similar_start: { count: 10, median: 480, p25: 200, p75: 900, share_over: [] }, curve },
      },
    };
    fakeApi({ "GET /api/checks/7": released });
    renderAt("/checks/7");
    expect(await screen.findByText("Reviews so far")).toBeTruthy();
    expect(screen.getByText("Steam game · out since Aug 15, 2026 · $14.99")).toBeTruthy();
    expect(screen.getByText("121 reviews after 3.5 months, more than 64% of similar games had at the same age.")).toBeTruthy();
    expect(screen.getByText(/started closest to this got a median of/).textContent).toContain("480");
    expect(screen.queryByText(/Only tags and price are used/)).toBeNull();
  });

  it("shows the forecast for an idea, with nothing to score it against", async () => {
    fakeApi({ "GET /api/checks/7": ideaCheck });
    renderAt("/checks/7");
    const card = await screen.findByRole("region", { name: "Forecast" });
    expect(card.textContent).toContain("12 months after launch");
    expect(card.textContent).toContain("40 to 1,200");
    expect(card.textContent).not.toContain("Actual");
    expect(card.textContent).toContain("nothing to score it against later");
  });

  it("scores a Steam game's forecast as each date passes", async () => {
    const game: Check = {
      ...ideaCheck,
      kind: "steam_game",
      app_id: 5,
      inputs: { app_id: 5 },
      result: {
        ...ideaResult,
        forecast: [
          { month: 1, low: 50, mid: 80, high: 120, method: "growth", due_date: "2026-12-16" },
          { month: 3, low: 150, mid: 240, high: 400, method: "growth", due_date: "2027-02-14" },
        ],
      },
    };
    fakeApi({
      "GET /api/checks/7/actuals": {
        launch_date: "2026-11-15",
        actuals: [
          { month: 1, reviews: 131, due_date: "2026-12-16" },
          { month: 3, reviews: null, due_date: "2027-02-14" },
        ],
      },
      "GET /api/checks/7": game,
    });
    renderAt("/checks/7");
    const card = await screen.findByRole("region", { name: "Forecast" });
    expect(card.textContent).toContain("grown the way similar games grew");
    expect(await screen.findByText("131 · above range")).toBeTruthy();
    expect(screen.getByText("Due Feb 14, 2027")).toBeTruthy();
  });

  it("scores actuals against the range", () => {
    const forecast = { month: 1, low: 50, mid: 80, high: 120, method: "growth" as const, due_date: null };
    expect(scoreForecast(49, forecast)).toBe("below range");
    expect(scoreForecast(50, forecast)).toBe("in range");
    expect(scoreForecast(121, forecast)).toBe("above range");
  });

  it("only warns about loose matches", () => {
    expect(matchNote(72.4)).toBe("The middle match is 72% by tags.");
    expect(matchNote(59)).toContain("rough guide");
  });

  it("waits a week before comparing a new game", async () => {
    const brandNew: Check = {
      ...ideaCheck,
      kind: "steam_game",
      inputs: { app_id: 5 },
      result: { ...ideaResult, target: { ...ideaResult.target, app_id: 5, launch_date: "2026-11-27", age_months: 0.1, age_days: 3, reviews_so_far: 32 } },
    };
    fakeApi({ "GET /api/checks/7": brandNew });
    renderAt("/checks/7");
    expect((await screen.findByText(/Out for 3 days with 32 reviews/)).textContent).toContain("after its first week");
    expect(screen.queryByText("Reviews so far")).toBeNull();
  });

  it("says a full first year in the past tense", () => {
    expect(describePace({ age_months: 12, reviews: 5000, ahead_of_pct: 91.6, similar_start: null, curve: [] }, 400)).toBe(
      "5,000 reviews in its first year, more than 92% of similar games had in theirs.",
    );
  });

  it("shows the current step while running and checks back until done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let answer: Check = { ...ideaCheck, status: "running", result: null, progress: "Getting first-year reviews for 12 of 50 games" };
      const urls: string[] = [];
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          urls.push(url);
          return new Response(JSON.stringify(answer), { status: 200 });
        }),
      );
      renderAt("/checks/7");
      expect((await screen.findByRole("status")).textContent).toContain("Getting first-year reviews for 12 of 50 games");
      expect((screen.getByRole("button", { name: "Run again" }) as HTMLButtonElement).disabled).toBe(true);

      answer = ideaCheck;
      await vi.advanceTimersByTimeAsync(CHECK_POLL_MS);
      expect(await screen.findByText("Median first-year reviews")).toBeTruthy();
      expect(screen.queryByRole("status")).toBeNull();

      const before = urls.length;
      await vi.advanceTimersByTimeAsync(CHECK_POLL_MS * 3);
      expect(urls.length).toBe(before); // Stops checking once it's done.
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows why a check failed", async () => {
    fakeApi({ "GET /api/checks/7": { ...ideaCheck, status: "failed", result: null, error: "Steam didn't answer: 503" } });
    renderAt("/checks/7");
    expect((await screen.findByRole("alert")).textContent).toBe("This check didn't finish. Steam didn't answer: 503");
  });

  it("says when no similar games turned up", async () => {
    fakeApi({ "GET /api/checks/7": { ...ideaCheck, result: { ...ideaResult, summary: null, comparables: [], same_price_band: true } } });
    renderAt("/checks/7");
    expect((await screen.findByText(/No close matches \(at least 50% by tags\) from the last 6 years turned up/)).textContent).toContain(
      "or any price",
    );
  });

  it("runs again with the same inputs, and deletes after asking", async () => {
    const calls = fakeApi({
      "GET /api/checks/7": ideaCheck,
      "POST /api/checks": { check_id: 8 },
      "GET /api/checks/8": { ...ideaCheck, check_id: 8 },
      "DELETE /api/checks/8": null,
      "GET /api/checks": [],
    });
    renderAt("/checks/7");
    await userEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/checks/8")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual(ideaCheck.inputs);

    // Wait for the new check's page, where the buttons work again.
    await waitFor(() => expect((screen.getByRole("button", { name: "Delete check" }) as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(screen.getByRole("button", { name: "Delete check" }));
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText("No checks yet.")).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/checks/8")).toBe(true);
  });

  it("shows an error for a missing check", async () => {
    fakeApi({});
    renderAt("/checks/99");
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't load this check");
  });
});

describe("Followers and wishlist rank", () => {
  const attention = {
    followers: 9877,
    followers_on: "2026-11-30",
    followers_week_ago: 9565,
    wishlist_rank: 244,
    wishlist_out_of: 5377,
    rank_on: "2026-11-30",
  };

  it("describes followers and rank in one line", () => {
    expect(topPercent(244, 5377)).toBe(5);
    expect(topPercent(1, 5377)).toBe(1);
    expect(describeAttention(attention)).toBe("9,877 followers (+312 in a week) · #244 of 5,377 most wishlisted (top 5%)");
    expect(describeAttention({ ...attention, followers_week_ago: null, wishlist_rank: null })).toBe("9,877 followers");
  });

  it("warns only for upcoming games near the top of the list", () => {
    expect(hypeNote(attention, false)).toContain("top 5%");
    expect(hypeNote(attention, true)).toBeNull(); // Already out: its own reviews tell the story.
    expect(hypeNote({ ...attention, wishlist_rank: 2000 }, false)).toBeNull();
    expect(hypeNote(null, false)).toBeNull();
    expect(hypeNote(attention, false)).toContain("Run the check again");
    expect(hypeNote(attention, false, true)).toContain("The forecast starts from its followers");
  });

  it("shows them on an upcoming game's check", async () => {
    fakeApi({
      "GET /api/checks/7/actuals": { launch_date: null, actuals: [] },
      "GET /api/checks/7": { ...ideaCheck, kind: "steam_game", app_id: 5, name: "Beastfolk Barber", inputs: { app_id: 5 }, attention },
    });
    renderAt("/checks/7");
    expect(await screen.findByText(/9,877 followers \(\+312 in a week\)/)).toBeTruthy();
    expect(screen.getByText(/top 5% of Steam's most-wishlisted list/)).toBeTruthy();
  });

  it("shows today's estimates on their own for a check saved before forecasts used them", async () => {
    const estimates = [
      { basis: "followers", followers: 9878, wishlists_low: 49390, wishlists_high: 148170, low: 82, mid: 220, high: 494, rank_from: null, rank_to: null, neighbors: null },
      { basis: "wishlist rank", followers: 8200, wishlists_low: 41000, wishlists_high: 123000, low: 68, mid: 182, high: 410, rank_from: 219, rank_to: 269, neighbors: 48 },
    ];
    fakeApi({
      "GET /api/checks/7/actuals": { launch_date: null, actuals: [] },
      "GET /api/checks/7": { ...ideaCheck, kind: "steam_game", app_id: 5, inputs: { app_id: 5 }, attention, estimates },
    });
    renderAt("/checks/7");
    const card = await screen.findByRole("region", { name: "Launch week estimate" });
    expect(card.textContent).toContain("Its followers9,87849,390 to 148,17022082 to 494");
    expect(card.textContent).toContain("Games ranked #219 to #269 (median of 48)");
    expect(card.textContent).toContain("5 to 15 wishlists per follower");
    expect(card.textContent).toContain("Run it again");
  });

  it("forecasts an upcoming game from its followers and rank in one card", async () => {
    const followers = { basis: "followers" as const, followers: 9878, wishlists_low: 49390, wishlists_high: 148170, low: 82, mid: 220, high: 494, rank_from: null, rank_to: null, neighbors: null };
    const rank = { ...followers, basis: "wishlist rank" as const, followers: 8200, low: 68, mid: 182, high: 410, rank_from: 219, rank_to: 269, neighbors: 48 };
    const result: CheckResult = {
      ...ideaResult,
      forecast: [
        { month: 1, low: 105, mid: 280, high: 630, method: "followers", due_date: null },
        { month: 12, low: 160, mid: 610, high: 2100, method: "followers", due_date: null },
      ],
      launch_week: { low: 75, mid: 200, high: 450, first_month_per_week: 1.4, growth_from: "all saved games", estimates: [followers] },
    };
    fakeApi({
      "GET /api/checks/7/actuals": { launch_date: null, actuals: [] },
      "GET /api/checks/7": { ...ideaCheck, kind: "steam_game", app_id: 5, inputs: { app_id: 5 }, result, attention, estimates: [followers, rank] },
    });
    renderAt("/checks/7");
    const card = await screen.findByRole("region", { name: "Forecast" });
    expect(card.textContent).toContain("The launch week comes from its followers and wishlist rank");
    expect(card.textContent).toContain("Launch week20075 to 450Not scored");
    expect(card.textContent).toContain("12 months after launch610160 to 2,100");
    expect(card.textContent).toContain("How the launch week was worked out");
    expect(card.textContent).toContain("Its followers9,87849,390 to 148,17022082 to 494");
    expect(card.textContent).toContain("Month 1 is 1.4 times the launch week");
    expect(card.textContent).toContain("use every saved game's growth instead");
    // A rank estimate showed up after the check ran, so it says to run it again.
    expect(card.textContent).toContain("Newer follower data is in");
    // One card, not two.
    expect(screen.queryByRole("region", { name: "Launch week estimate" })).toBeNull();
    expect(screen.getByText(/The forecast starts from its followers and wishlist rank. The other numbers/)).toBeTruthy();
  });

  it("leaves the estimate off games that are already out", async () => {
    const estimates = [
      { basis: "followers", followers: 10, wishlists_low: 50, wishlists_high: 150, low: 0, mid: 0, high: 1, rank_from: null, rank_to: null, neighbors: null },
    ];
    const out = { ...ideaResult, target: { ...ideaResult.target, launch_date: "2026-01-01", age_months: 11, age_days: 333 } };
    fakeApi({
      "GET /api/checks/7/actuals": { launch_date: "2026-01-01", actuals: [] },
      "GET /api/checks/7": { ...ideaCheck, kind: "steam_game", app_id: 5, inputs: { app_id: 5 }, result: out, estimates },
    });
    renderAt("/checks/7");
    await screen.findByRole("region", { name: "Forecast" });
    expect(screen.queryByRole("region", { name: "Launch week estimate" })).toBeNull();
  });
});

describe("Daily collecting line", () => {
  it("shows what the background jobs are doing", async () => {
    fakeApi({
      "GET /api/groups": [],
      "GET /api/jobs": { running: true, steps: ["Reading followers: 120 of 1,400 games"], catalog_games: 23400, catalog_ready: false },
    });
    renderAt("/");
    expect((await screen.findByRole("status")).textContent).toContain("Collecting today's data: Reading followers: 120 of 1,400 games");
  });

  it("stays out of the way when nothing is running", async () => {
    fakeApi({ "GET /api/groups": [], "GET /api/jobs": { running: false, steps: [], catalog_games: 0, catalog_ready: true } });
    renderAt("/");
    await screen.findByText("No groups yet.");
    expect(screen.queryByRole("status")).toBeNull();
  });
});
