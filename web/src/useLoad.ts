// Loads data for a page and keeps track of loading and errors.
import { useEffect, useState } from "react";

export interface Loaded<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
}

// Runs `load` when the page opens (and again when `key` changes), ignoring the answer if the
// user has already moved on to another page.
export function useLoad<T>(load: () => Promise<T>, key: string): Loaded<T> {
  const [state, setState] = useState<Loaded<T>>({ data: null, error: null, loading: true });
  useEffect(() => {
    let current = true;
    setState({ data: null, error: null, loading: true });
    load().then(
      (data) => current && setState({ data, error: null, loading: false }),
      (err: Error) => current && setState({ data: null, error: err.message, loading: false }),
    );
    return () => {
      current = false;
    };
    // `load` is a new function each render, so only `key` decides when to reload.
  }, [key]);
  return state;
}

export function usePageTitle(title: string): void {
  useEffect(() => {
    document.title = `${title} · Steam Data Tracker`;
  }, [title]);
}
