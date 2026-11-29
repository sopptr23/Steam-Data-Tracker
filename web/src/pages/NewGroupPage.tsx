// Making a group, or editing one (Figma: B2 · New group). Search for games on the left, see
// your picks on the right, then Create group. Editing a group uses the same page.
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { GameRow } from "../components/GameRow";
import { BackLink, Button, Card, ErrorBox, InputField, SearchBox } from "../components/ui";
import { describeRating, formatPrice } from "../format";
import type { GameSummary } from "../types";
import { usePageTitle } from "../useLoad";

export const MIN_PICKS = 2;
export const MAX_PICKS = 10;
export const SEARCH_DELAY_MS = 300;

// Searches Steam a moment after the user stops typing, and drops answers to older searches.
function useSearch(query: string) {
  const [results, setResults] = useState<GameSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const term = query.trim();
    if (!term) {
      setResults([]);
      setError(null);
      return;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api.search(term, controller.signal).then(
        (found) => {
          setResults(found);
          setError(null);
        },
        (err: Error) => {
          if (err.name !== "AbortError") setError(err.message);
        },
      );
    }, SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);
  return { results, error };
}

// When editing, loads the group's name and picks once.
function useExistingGroup(slug: string | undefined, onLoad: (name: string, picks: GameSummary[]) => void) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!slug) return;
    api
      .group(slug)
      .then(async (page) => {
        const ids = page.seeds.map((s) => s.app_id);
        const details = await api.games(ids).catch(() => [] as GameSummary[]);
        const byId = new Map(details.map((d) => [d.app_id, d]));
        const picks = page.seeds.map((s) => byId.get(s.app_id) ?? emptySummary(s.app_id, s.name));
        onLoad(page.name, picks);
      })
      .catch((err: Error) => setError(err.message));
    // Only reload when the group changes.
  }, [slug]);
  return error;
}

function emptySummary(appId: number, name: string): GameSummary {
  return { app_id: appId, name, price_cents: null, discount_pct: null, currency: null, rating_pct: null, review_count: null };
}

function searchDetail(game: GameSummary, picked: boolean): string {
  const parts = [describeRating(game.rating_pct, game.review_count)];
  if (game.price_cents != null) parts.unshift(formatPrice(game.price_cents, game.currency));
  if (picked) parts.push("already picked");
  return parts.join(" · ");
}

interface DeleteGroupProps {
  slug: string;
  name: string;
}

// "Delete group", which asks right on the page before deleting (no pop-up).
function DeleteGroup({ slug, name }: DeleteGroupProps) {
  const navigate = useNavigate();
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const remove = () =>
    api.deleteGroup(slug).then(
      () => navigate("/"),
      (err: Error) => setError(err.message),
    );
  return (
    <div className="confirm">
      {!asking && (
        <Button variant="subtle" className="button-danger" onClick={() => setAsking(true)}>
          Delete group
        </Button>
      )}
      {asking && (
        <>
          <span className="small">Delete "{name}"? The games' data stays.</span>
          <Button variant="primary" onClick={remove}>
            Yes, delete
          </Button>
          <Button variant="subtle" onClick={() => setAsking(false)}>
            Cancel
          </Button>
        </>
      )}
      {error && <ErrorBox message={error} />}
    </div>
  );
}

export function NewGroupPage() {
  const { slug } = useParams();
  const editing = Boolean(slug);
  usePageTitle(editing ? "Edit group" : "New group");
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [savedName, setSavedName] = useState("");
  const [picks, setPicks] = useState<GameSummary[]>([]);
  const [query, setQuery] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const search = useSearch(query);
  const loadError = useExistingGroup(slug, (groupName, groupPicks) => {
    setName(groupName);
    setSavedName(groupName);
    setPicks(groupPicks);
  });

  const pickedIds = new Set(picks.map((p) => p.app_id));
  const full = picks.length >= MAX_PICKS;
  const canSave = name.trim().length > 0 && picks.length >= MIN_PICKS && !saving;

  const add = (game: GameSummary) => setPicks((current) => [...current, game]);
  const remove = (appId: number) => setPicks((current) => current.filter((p) => p.app_id !== appId));
  const save = () => {
    setSaving(true);
    setSaveError(null);
    api.saveGroup({ name: name.trim(), seed_app_ids: picks.map((p) => p.app_id), slug }).then(
      (saved) => navigate(`/groups/${saved.slug}`),
      (err: Error) => {
        setSaving(false);
        setSaveError(err.message);
      },
    );
  };

  let hint = "We'll find the 100 games most like these and start tracking them every day.";
  if (picks.length < MIN_PICKS) hint = `Pick at least ${MIN_PICKS} games. ${hint}`;
  if (saving) hint = "Finding similar games on Steam. This takes about 30 seconds...";

  return (
    <main className="page">
      <div className="content">
        <header className="header">
          <BackLink />
          <h1 className="title-page">{editing ? "Edit group" : "New group"}</h1>
        </header>
        {loadError && <ErrorBox message={`Couldn't load this group: ${loadError}`} />}
        <div className="columns">
          <div className="form">
            <InputField label="Group name" value={name} onChange={setName} placeholder="e.g. Roguelike Deckbuilders" />
            <div className="label-row">
              <p className="body-strong">Pick 2 to 10 games</p>
              <p className="small muted">
                {picks.length} of {MAX_PICKS}
              </p>
            </div>
            <SearchBox
              label="Search Steam for a game"
              placeholder="Search Steam for a game"
              value={query}
              onChange={setQuery}
            />
            {search.error && <ErrorBox message={`Search didn't work: ${search.error}`} />}
            <div className="list" aria-label="Search results">
              {search.results.map((game) => {
                const picked = pickedIds.has(game.app_id);
                return (
                  <GameRow
                    key={game.app_id}
                    name={game.name}
                    detail={searchDetail(game, picked)}
                    action={
                      <Button size="small" disabled={picked || full} onClick={() => add(game)}>
                        {picked ? "Added" : "Add"}
                      </Button>
                    }
                  />
                );
              })}
            </div>
          </div>
          <Card gap={300}>
            <div className="label-row">
              <h2 className="body-strong">Your picks</h2>
              <p className="small muted">
                {picks.length} of {MAX_PICKS}
              </p>
            </div>
            {picks.length === 0 && <p className="empty-note">Search for a game on the left and add it here.</p>}
            {picks.map((game) => (
              <GameRow
                key={game.app_id}
                name={game.name}
                detail={describeRating(game.rating_pct, game.review_count)}
                action={
                  <Button variant="subtle" size="small" onClick={() => remove(game.app_id)} disabled={saving}>
                    Remove
                  </Button>
                }
              />
            ))}
            <p className="small muted">{hint}</p>
            {saveError && <ErrorBox message={saveError} />}
            <Button variant="primary" full disabled={!canSave} onClick={save}>
              {saving ? "Finding similar games..." : editing ? "Save changes" : "Create group"}
            </Button>
          </Card>
        </div>
        {editing && slug && <DeleteGroup slug={slug} name={savedName} />}
      </div>
    </main>
  );
}
