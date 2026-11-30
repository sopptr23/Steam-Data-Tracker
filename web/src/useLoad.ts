// Loads data for a page and keeps track of loading and errors.
import { useCallback, useEffect, useState } from "react";

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  // Loads the data again, keeping the current data on screen until the new data arrives.
  reload: () => void;
}

// Runs `load` when the page opens (and again when `key` changes or `reload` is called),
// ignoring the answer if the user has already moved on to another page.
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> {
  const [state, setState] = useState<Omit<Loaded<T>, "reload">>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);

  // A different page (key) starts from a blank state; a reload keeps what's shown.
  useEffect(() => {
    setState({ data: null, error: null, loading: true });
  }, [key]);

  useEffect(() => {
    let current = true;
    load().then(
      (data) => current && setState({ data, error: null, loading: false }),
      (err: Error) => current && setState((old) => ({ data: old.data, error: err.message, loading: false })),
    );
    return () => {
      current = false;
    };
    // `load` is a new function each render, so only `key` and `tick` decide when to reload.
  }, [key, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}

export function usePageTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · Steam Data Tracker`;
  }, [title]);
}
