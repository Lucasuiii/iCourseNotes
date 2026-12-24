import { useEffect, useRef } from 'react';

interface ShortcutHandlers {
  onSectionNotes: () => void;
  onSectionWorkbench: () => void;
  onFocusSearch: () => void;
  onToggleSidebar: () => void;
  onOpenSettings: () => void;
  onScan: () => void;
  onSync: () => void;
  onBatchExport: () => void;
}

export function useShortcuts(handlers: ShortcutHandlers) {
  const ref = useRef(handlers);
  ref.current = handlers;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey;
      if (!mod) return;
      const key = event.key.toLowerCase();
      const h = ref.current;

      if (key === '1' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onSectionNotes();
      } else if (key === '2' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onSectionWorkbench();
      } else if (key === 'f' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onFocusSearch();
      } else if (key === '\\' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onToggleSidebar();
      } else if (key === ',' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onOpenSettings();
      } else if (key === 'r' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onScan();
      } else if (key === 's' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onSync();
      } else if (key === 'e' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        h.onBatchExport();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}
