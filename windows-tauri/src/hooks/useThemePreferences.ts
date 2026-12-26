import { useCallback, useEffect, useRef, useState } from 'react';
import { createSerialQueue } from '../lib/asyncControl';
import { errorMessage, isTauriRuntime, native, rpc } from '../lib/ipc';
import { applyThemeToDocument, DEFAULT_PREFERENCES } from '../lib/theme';
import type { ToastMessage, UiPreferences } from '../lib/types';

export function useThemePreferences(toast: (text: string, kind?: ToastMessage['kind']) => void) {
  const [prefs, setPrefs] = useState<UiPreferences>(DEFAULT_PREFERENCES);
  const [resolvedTheme, setResolvedTheme] = useState<'light' | 'dark'>('light');
  const prefsRef = useRef<UiPreferences>(DEFAULT_PREFERENCES);
  prefsRef.current = prefs;
  const saveQueueRef = useRef(createSerialQueue());

  const syncDocument = useCallback((next: UiPreferences) => {
    const mode = applyThemeToDocument(next);
    setResolvedTheme(mode);
    if (!isTauriRuntime()) {
      document.documentElement.dataset.material = 'none';
      return;
    }
    void native.applyMaterial(next.material, mode === 'dark').catch(() => {
      // Fall back to opaque paper surface on Windows 10 / RDP / disabled transparency.
      document.documentElement.dataset.material = 'none';
    });
  }, []);

  useEffect(() => {
    syncDocument(prefs);
  }, [prefs, syncDocument]);

  useEffect(() => {
    if (prefs.appearance !== 'system' || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => syncDocument(prefsRef.current);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, [prefs.appearance, syncDocument]);

  const hydratePrefs = useCallback((saved: Partial<UiPreferences> | null | undefined) => {
    if (saved) {
      const merged = { ...DEFAULT_PREFERENCES, ...saved };
      prefsRef.current = merged;
      setPrefs(merged);
    }
  }, []);

  const updatePrefs = useCallback(
    async (patch: Partial<UiPreferences>) => {
      return saveQueueRef.current.enqueue(async () => {
        const previous = prefsRef.current;
        const optimistic = { ...previous, ...patch };
        prefsRef.current = optimistic;
        setPrefs(optimistic);
        try {
          const saved = await rpc.call<UiPreferences>('ui.save_preferences', patch);
          if (saved) {
            prefsRef.current = saved;
            setPrefs(saved);
          }
        } catch (err) {
          prefsRef.current = previous;
          setPrefs(previous);
          toast(errorMessage(err), 'error');
        }
      });
    },
    [toast]
  );

  return { prefs, resolvedTheme, hydratePrefs, updatePrefs };
}
