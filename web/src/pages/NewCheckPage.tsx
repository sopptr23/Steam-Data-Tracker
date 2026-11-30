// Starting a check: either pick a Steam game (out or coming soon), or describe a game idea with
// its Steam tags, price and planned release month. The check runs in the background and its
// page fills in when it's done.
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { GameRow } from "../components/GameRow";
import { BackLink, Button, Card, ErrorBox, InputField, SearchBox, Tabs } from "../components/ui";
import { describeRating, dollarsToCents, formatPrice } from "../format";
import type { CheckRequest, SteamTag } from "../types";
import { useLoad, usePageTitle } from "../useLoad";
import { useSearch } from "./NewGroupPage";

export const MIN_TAGS = 2;
export const MAX_TAGS = 10;
const TAG_MATCHES_SHOWN = 8;

// Starts a check and opens its page. Shared by both tabs.
function useStartCheck() {
  const navigate = useNavigate();
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const start = (body: CheckRequest) => {
    setStarting(true);
    setError(null);
    api.startCheck(body).then(
      (started) => navigate(`/checks/${started.check_id}`),
      (err: Error) => {
        setStarting(false);
        setError(err.message);
      },
    );
  };
  return { start, starting, error };
}

function PriceBandToggle({ checked, onChange }: { checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <label className="check-field">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span>
        <span className="body-strong">Same price range only</span>
        <span className="small muted block">Free, under $10, $10 to $19.99, or $20 and up</span>
      </span>
    </label>
  );
}

function SteamGameTab() {
  const [query, setQuery] = useState("");
  const [sameBand, setSameBand] = useState(false);
  const search = useSearch(query);
  const { start, starting, error } = useStartCheck();
  return (
    <div className="form form-wide">
      <p className="small muted">
        For a game that's out, its reviews so far are compared with similar games at the same age. For
        one that isn't out yet, only its tags and price are used.
      </p>
      <SearchBox label="Search Steam for a game" placeholder="Search Steam for a game" value={query} onChange={setQuery} />
      {search.error && <ErrorBox message={`Search didn't work: ${search.error}`} />}
      <div className="list" aria-label="Search results">
        {search.results.map((game) => (
          <GameRow
            key={game.app_id}
            name={game.name}
            detail={[game.price_cents != null && formatPrice(game.price_cents, game.currency), describeRating(game.rating_pct, game.review_count)]
              .filter(Boolean)
              .join(" · ")}
            action={
              <Button size="small" disabled={starting} onClick={() => start({ app_id: game.app_id, same_price_band: sameBand })}>
                Check
              </Button>
            }
          />
        ))}
      </div>
      <PriceBandToggle checked={sameBand} onChange={setSameBand} />
      {starting && <p className="small muted">Starting the check...</p>}
      {error && <ErrorBox message={error} />}
    </div>
  );
}

// The tags whose name contains the search text, leaving out ones already picked.
export function matchTags(tags: SteamTag[], query: string, picked: Set<number>): SteamTag[] {
  const term = query.trim().toLowerCase();
  if (!term) return [];
  return tags.filter((t) => !picked.has(t.tag_id) && t.name.toLowerCase().includes(term)).slice(0, TAG_MATCHES_SHOWN);
}

// What's stopping the idea from being checked, or null when it's ready.
export function ideaProblem(tagCount: number, priceText: string): string | null {
  if (tagCount < MIN_TAGS) return `Pick at least ${MIN_TAGS} tags.`;
  const cents = dollarsToCents(priceText);
  if (cents != null && (Number.isNaN(cents) || cents > 100_000)) return "The price should look like 14.99 (or 0 for free).";
  return null;
}

function GameIdeaTab() {
  const tagList = useLoad(api.tags, "tags");
  const [name, setName] = useState("");
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<SteamTag[]>([]);
  const [price, setPrice] = useState("");
  const [month, setMonth] = useState("");
  const [sameBand, setSameBand] = useState(false);
  const { start, starting, error } = useStartCheck();

  const pickedIds = new Set(picked.map((t) => t.tag_id));
  const matches = matchTags(tagList.data ?? [], query, pickedIds);
  const full = picked.length >= MAX_TAGS;
  const problem = ideaProblem(picked.length, price);
  const run = () => {
    const cents = dollarsToCents(price);
    start({
      name: name.trim() || undefined,
      tag_ids: picked.map((t) => t.tag_id),
      price_cents: cents ?? undefined,
      release_month: month || undefined,
      same_price_band: sameBand,
    });
  };

  return (
    <div className="columns">
      <div className="form">
        <InputField label="Name (optional)" value={name} onChange={setName} placeholder="e.g. Co-op heist roguelike" />
        <div className="field">
          <span>Steam tags</span>
          <SearchBox label="Search Steam tags" placeholder="Search Steam tags, like Roguelike" value={query} onChange={setQuery} />
        </div>
        {tagList.error && <ErrorBox message={`Couldn't load Steam tags: ${tagList.error}`} />}
        {query.trim() && matches.length === 0 && tagList.data && <p className="empty-note">No tags match "{query.trim()}".</p>}
        <div className="list" aria-label="Matching tags">
          {matches.map((tag) => (
            <GameRow
              key={tag.tag_id}
              name={tag.name}
              action={
                <Button
                  size="small"
                  disabled={full}
                  onClick={() => {
                    setPicked((current) => [...current, tag]);
                    setQuery("");
                  }}
                >
                  Add
                </Button>
              }
            />
          ))}
        </div>
        <label className="field">
          <span>Price in US dollars</span>
          <input className="input" inputMode="decimal" value={price} placeholder="e.g. 14.99 (empty or 0 is free)" onChange={(e) => setPrice(e.target.value)} />
        </label>
        <label className="field">
          <span>Planned release (optional, only saved with the check)</span>
          <input className="input" type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        </label>
        <PriceBandToggle checked={sameBand} onChange={setSameBand} />
      </div>
      <Card gap={300}>
        <div className="label-row">
          <h2 className="body-strong">Picked tags</h2>
          <p className="small muted">
            {picked.length} of {MAX_TAGS}
          </p>
        </div>
        {picked.length === 0 && <p className="empty-note">No tags picked yet. The first ones count the most.</p>}
        {picked.map((tag, i) => (
          <GameRow
            key={tag.tag_id}
            name={`${i + 1}. ${tag.name}`}
            detail={i === 0 ? "Counts the most" : undefined}
            action={
              <Button variant="subtle" size="small" disabled={starting} onClick={() => setPicked((c) => c.filter((t) => t.tag_id !== tag.tag_id))}>
                Remove
              </Button>
            }
          />
        ))}
        <p className="small muted">{problem ?? "Takes a minute or two. Similar games come from the last 6 years."}</p>
        {error && <ErrorBox message={error} />}
        <Button variant="primary" full disabled={problem != null || starting} onClick={run}>
          {starting ? "Starting..." : "Run check"}
        </Button>
      </Card>
    </div>
  );
}

export function NewCheckPage() {
  usePageTitle("New check");
  const [params, setParams] = useSearchParams();
  return (
    <main className="page">
      <div className="content">
        <header className="header">
          <BackLink to="/checks" label="Checks" />
          <h1 className="title-page">New check</h1>
        </header>
        <Tabs
          label="What to check"
          active={params.get("tab") ?? "game"}
          onChange={(id) => setParams({ tab: id }, { replace: true })}
          tabs={[
            { id: "game", label: "Steam game", content: <SteamGameTab /> },
            { id: "idea", label: "Game idea", content: <GameIdeaTab /> },
          ]}
        />
      </div>
    </main>
  );
}
