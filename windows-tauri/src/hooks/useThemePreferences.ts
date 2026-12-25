import { useCallback, useEffect, useState } from 'react';
import { errorMessage, native, rpc } from '../lib/ipc';
import { applyThemeToDocument, DEFAULT_PREFERENCES } from '../lib/theme';
import type { ToastMessage, UiPreferences } from '../lib/types';

export function useThemePreferences(toast: (text: string, kind?: ToastMessage['kind']) => void) {
  const [prefs, setPrefs] = useState<UiPreferences>(DEFAULT_PREFERENCES);
  const [resolvedTheme, setResolvedTheme] = useState<'light' | 'dark'>('light');

  const syncDocument = useCallback((next: UiPreferences) => {
    const mode = applyThemeToDocument(next);
    setResolvedTheme(mode);
    void native.applyMaterial(next.material, mode === 'dark');
  }, []);

  useEffect(() => {
    syncDocument(prefs);
  }, [prefs, syncDocument]);

  useEffect(() => {
    if (prefs.appearance !== 'system' || typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => syncDocument(prefs);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, [prefs, syncDocument]);

  const hydratePrefs = useCallback((saved: Partial<UiPreferences> | null | undefined) => {
    if (saved) {
      setPrefs({ ...DEFAULT_PREFERENCES, ...saved });
    }
  }, []);

  const updatePrefs = useCallback(
    async (patch: Partial<UiPreferences>) => {
      let previous: UiPreferences | null = null;
      setPrefs((prev) => {
        previous = prev;
        return { ...prev, ...patch };
      });
      try {
        const saved = await rpc.call<UiPreferences>('ui.save_preferences', patch);
        if (saved) setPrefs(saved);
      } catch (err) {
        if (previous) setPrefs(previous);
        toast(errorMessage(err), 'error');
      }
    },
    [toast]
  );

  return { prefs, resolvedTheme, hydratePrefs, updatePrefs };
}
