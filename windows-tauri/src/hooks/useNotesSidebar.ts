import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import { createLatestRequestGuard } from '../lib/asyncControl';
import { canReorderCourses } from '../lib/notesUtils';
import type { ToastMessage } from '../lib/types';

export interface UseNotesSidebarParams {
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useNotesSidebar({ toast }: UseNotesSidebarParams) {
  const [searchQuery, setSearchQuery] = useState('');
  const [searchMatchIds, setSearchMatchIds] = useState<Set<string> | null>(null);
  const [courseOrder, setCourseOrder] = useState<Record<string, string[]>>({});

  const searchGuardRef = useRef(createLatestRequestGuard());
  const searchQueryRef = useRef(searchQuery);
  searchQueryRef.current = searchQuery;

  useEffect(() => {
    const trimmed = searchQuery.trim();
    const token = searchGuardRef.current.next();
    if (!trimmed) {
      setSearchMatchIds(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(async () => {
      try {
        const res = await rpc.call<{ ids: string[] }>('notes.search', { query: trimmed });
        if (!cancelled && searchGuardRef.current.isCurrent(token)) {
          setSearchMatchIds(new Set(res.ids || []));
        }
      } catch {
        if (!cancelled && searchGuardRef.current.isCurrent(token)) {
          setSearchMatchIds(new Set());
        }
      }
    }, 180);
    return () => {
      cancelled = true;
      searchGuardRef.current.invalidate();
      window.clearTimeout(timer);
    };
  }, [searchQuery]);

  const hydrateCourseOrder = useCallback((saved: Record<string, string[]> | undefined) => {
    setCourseOrder(saved ? { ...saved } : {});
  }, []);

  const handleTermChange = useCallback((_term?: string) => {
    searchGuardRef.current.invalidate();
    setSearchQuery('');
    setSearchMatchIds(null);
  }, []);

  const handleUpdateCourseOrder = useCallback(
    async (term: string, order: string[]) => {
      if (!canReorderCourses(searchQueryRef.current)) return;
      setCourseOrder((prev) => ({ ...prev, [term]: order }));
      try {
        await rpc.call('ui.save_reader_state', { course_order: { [term]: order } });
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [toast]
  );

  return {
    searchQuery,
    setSearchQuery,
    searchMatchIds,
    isSearching: !canReorderCourses(searchQuery),
    courseOrder,
    hydrateCourseOrder,
    handleTermChange,
    handleUpdateCourseOrder,
  };
}
