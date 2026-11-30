import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import type { GameSummary, GroupPage } from "../types";
import { POLL_MS, RefreshBanner } from "./GroupPage";

// A fake API: maps "METHOD path" to a JSON answer, and remembers every request.
function fakeApi(routes: Record<string, unknown>) {
  const calls: { method: string; url: string; body?: unknown }[] = [];
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const key = Object.keys(routes).find((k) => k === `${method} ${url}` || (k.endsWith("*") && `${method} ${url}`.startsWith(k.slice(0, -1))));
    if (!key) return new Response(JSON.stringify({ detail: "not found" }), { status: 404 });
    return new Response(JSON.stringify(routes[key]), { status: method === "POST" ? 201 : 200 });
  });
  vi.stubGlobal("fetch", fetchMock);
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

const balatro: GameSummary = {
  app_id: 2379780,
  name: "Balatro",
  price_cents: 1499,
  discount_pct: 0,
  currency: "USD",
  rating_pct: 97,
  review_count: 163516,
};
const spire: GameSummary = { ...balatro, app_id: 646570, name: "Slay the Spire", review_count: 193720 };

describe("Groups page", () => {
  it("starts with New group, then the saved groups", async () => {
    fakeApi({
      "GET /api/groups": [
        { slug: "decks", name: "Roguelike Deckbuilders", game_count: 100, seed_names: ["Balatro", "Slay the Spire"], top_tags: ["Card Game"] },
      ],
    });
    renderAt("/");
    expect(screen.getByRole("link", { name: /New group/ }).getAttribute("href")).toBe("/new");
    const row = await screen.findByRole("link", { name: /Roguelike Deckbuilders/ });
    expect(row.getAttribute("href")).toBe("/groups/decks");
    expect(row.textContent).toContain("100 games · Balatro, Slay the Spire");
  });

  it("says when there are no groups yet", async () => {
    fakeApi({ "GET /api/groups": [] });
    renderAt("/");
    expect(await screen.findByText(/No groups yet/)).toBeTruthy();
  });

  it("shows an error when the API is down", async () => {
    fakeApi({});
    renderAt("/");
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't load groups");
  });
});

describe("New group page", () => {
  it("searches, picks games, and creates the group", async () => {
    const calls = fakeApi({
      "GET /api/search*": [balatro, spire],
      "POST /api/groups": { slug: "deckbuilders" },
      "GET /api/groups/deckbuilders": null,
    });
    const user = userEvent.setup();
    renderAt("/new");

    const create = screen.getByRole("button", { name: "Create group" });
    expect((create as HTMLButtonElement).disabled).toBe(true);
    await user.type(screen.getByLabelText("Group name"), "Deckbuilders");
    await user.type(screen.getByLabelText("Search Steam for a game"), "sla");
    const addButtons = await screen.findAllByRole("button", { name: "Add" }, { timeout: 2000 });
    await user.click(addButtons[0]);
    await user.click(screen.getAllByRole("button", { name: "Add" })[0]);

    expect(screen.getAllByText("2 of 10")).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Added" })).toHaveLength(2);
    expect((create as HTMLButtonElement).disabled).toBe(false);
    await user.click(create);

    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    const post = calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({ name: "Deckbuilders", seed_app_ids: [2379780, 646570] });
    expect(calls.some((c) => c.url.startsWith("/api/search?q=sla"))).toBe(true);
  });

  it("removes a pick", async () => {
    fakeApi({ "GET /api/search*": [balatro] });
    const user = userEvent.setup();
    renderAt("/new");
    await user.type(screen.getByLabelText("Search Steam for a game"), "bal");
    await user.click(await screen.findByRole("button", { name: "Add" }, { timeout: 2000 }));
    await user.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.getByText("No games picked yet.")).toBeTruthy();
  });
});

const page: GroupPage = {
  slug: "decks",
  name: "Roguelike Deckbuilders",
  updated_on: "2026-11-28",
  max_games: 100,
  required_tag_ids: [],
  excluded_tag_ids: [],
  seeds: [{ app_id: 2379780, name: "Balatro" }],
  stats: { peak_players: null, peak_change_pct: null, avg_rating_pct: 88, games_tracked: 2, seeds: 1, avg_price_cents: null, on_sale: 0 },
  players_series: [],
  likes: [{ text: "deck building", reviews: 412 }],
  dislikes: [],
  review_count: 600,
  movers: [],
  top_tags: ["Card Game", "Roguelike"],
  games: [],
  refreshing: null,
};

describe("Group page", () => {
  it("shows the numbers it has and says what's still coming", async () => {
    fakeApi({ "GET /api/groups/decks": page });
    renderAt("/groups/decks");
    expect(await screen.findByRole("heading", { name: "Roguelike Deckbuilders" })).toBeTruthy();
    expect(screen.getByText("88%")).toBeTruthy();
    expect(screen.getByText("deck building")).toBeTruthy();
    expect(screen.getByText("Not enough reviews saved yet.")).toBeTruthy();
    expect(screen.getByText(/No player history yet/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Export CSV" }).getAttribute("href")).toBe("/api/groups/decks/export.csv");
    expect(screen.getByRole("link", { name: "Edit group" }).getAttribute("href")).toBe("/groups/decks/edit");
    expect(screen.queryByRole("status")).toBeNull(); // No banner when nothing is being collected.
  });

  it("shows a banner while collecting and checks back until it's done", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let answer: GroupPage = { ...page, refreshing: "players" };
      const calls = fakeApi({});
      vi.stubGlobal(
        "fetch",
        vi.fn(async (url: string) => {
          calls.push({ method: "GET", url });
          return new Response(JSON.stringify(answer), { status: 200 });
        }),
      );
      renderAt("/groups/decks");
      expect((await screen.findByRole("status")).textContent).toContain("now: player counts");

      answer = { ...page, refreshing: null, stats: { ...page.stats, avg_rating_pct: 91 } };
      await vi.advanceTimersByTimeAsync(POLL_MS);
      expect(await screen.findByText("91%")).toBeTruthy();
      expect(screen.queryByRole("status")).toBeNull();

      const before = calls.length;
      await vi.advanceTimersByTimeAsync(POLL_MS * 3);
      expect(calls.length).toBe(before); // Stops checking once collecting is done.
    } finally {
      vi.useRealTimers();
    }
  });

  it("says the weekly change comes later when there's a peak but no last week yet", async () => {
    fakeApi({ "GET /api/groups/decks": { ...page, stats: { ...page.stats, peak_players: 298144 } } });
    renderAt("/groups/decks");
    expect(await screen.findByText("298,144")).toBeTruthy();
    expect(screen.getByText("Change vs last week shows after 7 days")).toBeTruthy();
  });

  it("splits the page into tabs and remembers the chosen one in the address", async () => {
    fakeApi({ "GET /api/groups/decks": page });
    const user = userEvent.setup();
    renderAt("/groups/decks");
    const overview = await screen.findByRole("tab", { name: "Overview" });
    expect(overview.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("tabpanel", { name: "Overview" }).textContent).toContain("Peak players, last 30 days");

    await user.click(screen.getByRole("tab", { name: "Reviews" }));
    expect(screen.getByRole("tabpanel", { name: "Reviews" }).textContent).toContain("deck building");
    expect(screen.queryByRole("tabpanel", { name: "Overview" })).toBeNull();

    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Games (0)" }).getAttribute("aria-selected")).toBe("true");
  });

  it("opens the tab named in the address", async () => {
    fakeApi({ "GET /api/groups/decks": page });
    renderAt("/groups/decks?tab=reviews");
    expect((await screen.findByRole("tab", { name: "Reviews" })).getAttribute("aria-selected")).toBe("true");
  });

  it("says when reviews are being read", () => {
    render(<RefreshBanner status="reviews" />);
    expect(screen.getByRole("status").textContent).toContain("reading recent reviews");
  });

  it("edit page loads the group's name and picks", async () => {
    fakeApi({ "GET /api/groups/decks": page, "GET /api/games?ids=2379780": [balatro] });
    renderAt("/groups/decks/edit");
    expect(await screen.findByDisplayValue("Roguelike Deckbuilders")).toBeTruthy();
    expect(await screen.findByText("97% positive · 163,516 reviews")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Delete group" }));
    expect(screen.getByRole("button", { name: "Yes, delete" })).toBeTruthy();
  });
});
