import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Page } from "./api";

export function useResource<T>(path: string | null) {
  const [result, setResult] = useState<{ path: string; value: T } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const generation = useRef(0);
  const reload = useCallback(async () => {
    const request = ++generation.current;
    if (!path) { setLoading(false); return; }
    setLoading(true);
    try {
      const result = await api.get<T>(path);
      if (request !== generation.current) return;
      setResult({ path, value: result });
      setError(null);
    } catch (e) {
      if (request === generation.current) setError((e as Error).message);
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    setResult(null);
    setError(null);
    setLoading(true);
    void reload();
    return () => { generation.current++; };
  }, [reload]);

  return { data: result?.path === path ? result.value : null, error, loading: !!path && (loading || result?.path !== path && !error), reload };
}

/** A list endpoint that reports its total in X-Total-Count. */
export function usePaged<T>(path: string | null) {
  const [page, setPage] = useState<{ path: string; value: Page<T> } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const generation = useRef(0);
  const reload = useCallback(async () => {
    const request = ++generation.current;
    if (!path) { setLoading(false); return; }
    setLoading(true);
    try {
      const result = await api.getPage<T>(path);
      if (request !== generation.current) return;
      setPage({ path, value: result });
      setError(null);
    } catch (e) {
      if (request === generation.current) setError((e as Error).message);
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    setPage(null);
    setError(null);
    setLoading(true);
    void reload();
    return () => { generation.current++; };
  }, [reload]);

  const current = page?.path === path ? page.value : null;
  return { data: current?.rows ?? null, total: current?.total ?? 0, error, loading: !!path && (loading || !current && !error), reload };
}

/** Call fn every `ms` while `active` is true (stops when the tab is hidden). */
export function usePolling(fn: () => void, ms: number, active = true) {
  const saved = useRef(fn);
  saved.current = fn;
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      if (!document.hidden) saved.current();
    }, ms);
    return () => window.clearInterval(id);
  }, [ms, active]);
}

export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const run = useCallback(async <T,>(fn: () => Promise<T>, success?: string): Promise<T | undefined> => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const r = await fn();
      if (success) setMessage(success);
      return r;
    } catch (e) {
      setError((e as Error).message);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);

  return { busy, error, message, run, setError };
}
