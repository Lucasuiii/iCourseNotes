import { useEffect } from 'react';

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
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey;
      if (!mod) return;
      const key = event.key.toLowerCase();

      if (key === '1' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onSectionNotes();
      } else if (key === '2' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onSectionWorkbench();
      } else if (key === 'f' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onFocusSearch();
      } else if (key === '\\' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onToggleSidebar();
      } else if (key === ',' && !event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onOpenSettings();
      } else if (key === 'r' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onScan();
      } else if (key === 's' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onSync();
      } else if (key === 'e' && event.shiftKey && !event.altKey) {
        event.preventDefault();
        handlers.onBatchExport();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handlers]);
}
