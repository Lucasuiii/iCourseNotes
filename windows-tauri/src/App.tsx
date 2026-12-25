import { useCallback, useEffect, useRef, useState } from 'react';
import { HardwarePanel } from './components/HardwarePanel';
import {
  ApprovalModal,
  BatchReviewModal,
  CoursePickerModal,
  EnrollmentModal,
  ExportModal,
  LocalTitlesModal,
  OnboardingModal,
  PublishModal,
  ReviewBlockedModal,
  ServiceEditorModal,
} from './components/Modals';
import type { ReaderFrameHandle } from './components/ReaderFrame';
import { TitleBar } from './components/TitleBar';
import { ToastStack } from './components/ToastStack';
import { useEnvInstaller } from './hooks/useEnvInstaller';
import { useReaderWorkspace } from './hooks/useReaderWorkspace';
import { useShortcuts } from './hooks/useShortcuts';
import { useThemePreferences } from './hooks/useThemePreferences';
import { createSerialQueue, removeServiceFromAi, resolveHandoutDestination, stripTransientAiKeys } from './lib/aiContract';
import { executeAnnotationSummaryExport, executeNoteExport } from './lib/exportActions';
import { errorMessage, isReviewBlockedError, loadDemoHardwareHistory, native, rpc } from './lib/ipc';
import {
  createLatestRequestGuard,
  isReviewableNote,
  summarizeApproveMany,
  summarizePublishMany,
  type PublishManyItemResult,
} from './lib/notesUtils';
import {
  type QueueSettledEvent,
  RecognitionMonitor,
  useHardwareHistory,
  useQueueSnapshot,
  useSyncStatus,
} from './lib/recognitionMonitor';
import type {
  AccountInfo,
  AIServiceProfile,
  AISettings,
  AITaskKey,
  AnnotationItem,
  AppSection,
  AttentionItem,
  CourseItem,
  GithubProfile,
  LocalTitleItem,
  MaterialFile,
  McpStatusInfo,
  NoteMeta,
  NotePayload,
  QueueStatus,
  ReaderState,
  RemoteComparison,
  SettingsSnapshot,
  SummaryPromptsSnapshot,
  ToastMessage,
  UiPreferences,
  WorkbenchTab,
} from './lib/types';
import { AboutFeaturesView } from './views/AboutFeaturesView';
import { AccountWorkspaceView } from './views/AccountWorkspaceView';
import { AIServicesView } from './views/AIServicesView';
import { CampusAccountView } from './views/CampusAccountView';
import { CourseSubscriptionsView } from './views/CourseSubscriptionsView';
import { LocalEnvView } from './views/LocalEnvView';
import { MaterialsView } from './views/MaterialsView';
import { NotesScreen } from './views/NotesScreen';
import { RecognizeView } from './views/RecognizeView';
import { SummaryStylesView } from './views/SummaryStylesView';
import { SyncView } from './views/SyncView';
import { WorkbenchScreen } from './views/WorkbenchScreen';

function RecognizeHardwarePanel({ monitor }: { monitor: RecognitionMonitor }) {
  const history = useHardwareHistory(monitor);
  return <HardwarePanel history={history} />;
}

function RecognizeTab({
  monitor,
  primaryModelName,
  workspaceMode,
  scanning,
  onScan,
  onOpenCoursePicker,
  onImportAudio,
  onEnqueue,
  onPause,
  onResume,
  onOpenMaterials,
  onGoToNote,
}: {
  monitor: RecognitionMonitor;
  primaryModelName: string;
  workspaceMode?: 'personal' | 'project';
  scanning: boolean;
  onScan: () => void;
  onOpenCoursePicker: () => void;
  onImportAudio: () => void;
  onEnqueue: (lectureIds: string[]) => void;
  onPause: () => void;
  onResume: () => void;
  onOpenMaterials: (courseId: string) => void;
  onGoToNote: (noteId: string) => void;
}) {
  const queue = useQueueSnapshot(monitor);
  return (
    <RecognizeView
      queue={queue}
      hardwareSlot={<RecognizeHardwarePanel monitor={monitor} />}
      primaryModelName={primaryModelName}
      workspaceMode={workspaceMode}
      scanning={scanning}
      onScan={onScan}
      onOpenCoursePicker={onOpenCoursePicker}
      onImportAudio={onImportAudio}
      onEnqueue={onEnqueue}
      onPause={onPause}
      onResume={onResume}
      onOpenMaterials={onOpenMaterials}
      onGoToNote={onGoToNote}
    />
  );
}

function SyncTab({
  monitor,
  workspaceMode,
  repository,
  notes,
  syncing,
  mcpStatus,
  mcpBusy,
  onRefreshMcp,
  onInstallMcp,
  onUninstallMcp,
  onSyncNotes,
  onOpenBatchReview,
  onOpenCompare,
  onBatchPublish,
  onOpenLocalTitles,
  onGoToNote,
}: {
  monitor: RecognitionMonitor;
  workspaceMode?: 'personal' | 'project';
  repository: string;
  notes: NoteMeta[];
  syncing: boolean;
  mcpStatus: McpStatusInfo | null;
  mcpBusy: boolean;
  onRefreshMcp: () => void;
  onInstallMcp: (agentId?: string, label?: string) => void;
  onUninstallMcp: (agentId?: string, label?: string) => void;
  onSyncNotes: (opts?: { shareTitles?: boolean; updateSharedTitles?: boolean }) => void;
  onOpenBatchReview: () => void;
  onOpenCompare: (noteId: string) => void;
  onBatchPublish: (noteIds: string[]) => void;
  onOpenLocalTitles: () => void;
  onGoToNote: (noteId: string) => void;
}) {
  const syncStatus = useSyncStatus(monitor);
  return (
    <SyncView
      workspaceMode={workspaceMode}
      repository={repository}
      queue={syncStatus}
      notes={notes}
      syncing={syncing}
      mcpStatus={mcpStatus}
      mcpBusy={mcpBusy}
      onRefreshMcp={onRefreshMcp}
      onInstallMcp={onInstallMcp}
      onUninstallMcp={onUninstallMcp}
      onSyncNotes={onSyncNotes}
      onOpenBatchReview={onOpenBatchReview}
      onOpenCompare={onOpenCompare}
      onBatchPublish={onBatchPublish}
      onOpenLocalTitles={onOpenLocalTitles}
      onGoToNote={onGoToNote}
    />
  );
}

export default function App() {
  const [section, setSection] = useState<AppSection>('notes');
  const [wbTab, setWbTab] = useState<WorkbenchTab>('recognize');
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidebarWidth, setSidebarWidth] = useState(252);

  const [notes, setNotes] = useState<NoteMeta[]>([]);
  const [selectedNoteId, setSelectedNoteId] = useState('');
  const [activeNote, setActiveNote] = useState<NotePayload | null>(null);
  const [annotations, setAnnotations] = useState<AnnotationItem[]>([]);
  const [searchQuery, setSearchQuery] = useState('');
  const [searchMatchIds, setSearchMatchIds] = useState<Set<string> | null>(null);
  const [courseOrder, setCourseOrder] = useState<Record<string, string[]>>({});
  const [annotationSummaryOpen, setAnnotationSummaryOpen] = useState(false);
  const [annotationsHidden, setAnnotationsHidden] = useState(false);
  const [showTocButton, setShowTocButton] = useState(false);

  const [attention, setAttention] = useState<AttentionItem[]>([]);
  const [materials, setMaterials] = useState<Record<string, MaterialFile[]>>({});
  const [materialsCourseId, setMaterialsCourseId] = useState<string | undefined>(undefined);
  const [courses, setCourses] = useState<CourseItem[]>([]);
  const [settings, setSettings] = useState<SettingsSnapshot | null>(null);
  const [prompts, setPrompts] = useState<SummaryPromptsSnapshot | null>(null);
  const [profile, setProfile] = useState<GithubProfile | null>(null);
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);

  const [scanning, setScanning] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [mcpStatus, setMcpStatus] = useState<McpStatusInfo | null>(null);
  const [mcpBusy, setMcpBusy] = useState(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const [approvalTarget, setApprovalTarget] = useState<NoteMeta | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [publishCompare, setPublishCompare] = useState<RemoteComparison | null>(null);
  const [batchReviewOpen, setBatchReviewOpen] = useState(false);
  const [localTitles, setLocalTitles] = useState<LocalTitleItem[] | null>(null);
  const [coursePickerTarget, setCoursePickerTarget] = useState<'scan' | 'local' | 'cloud' | null>(null);
  const [serviceEditor, setServiceEditor] = useState<{
    open: boolean;
    initial?: AIServiceProfile;
    presetKind?: AIServiceProfile['kind'];
    presetName?: string;
  }>({ open: false });
  const [enrollmentStuid, setEnrollmentStuid] = useState<string | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [blockedReviewIds, setBlockedReviewIds] = useState<string[] | null>(null);

  const readerRef = useRef<ReaderFrameHandle | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const searchGuardRef = useRef(createLatestRequestGuard());
  const noteLoadGuardRef = useRef(createLatestRequestGuard());
  const selectedNoteIdRef = useRef(selectedNoteId);
  selectedNoteIdRef.current = selectedNoteId;
  const aiStateRef = useRef<AISettings | null>(settings?.ai || null);
  aiStateRef.current = settings?.ai || null;
  const aiSaveQueueRef = useRef(createSerialQueue());
  const toastSeq = useRef(1);
  const queueSettledRef = useRef<(event: QueueSettledEvent) => void>(() => {});

  const [monitor] = useState(
    () =>
      new RecognitionMonitor({
        fetchStatus: () => rpc.call<QueueStatus>('status.get'),
        fetchHardware: () => rpc.call('hardware.sample'),
        onQueueSettled: (event) => queueSettledRef.current(event),
      })
  );

  useEffect(() => {
    monitor.start();
    return () => monitor.stop();
  }, [monitor]);

  const toast = useCallback((text: string, kind: ToastMessage['kind'] = 'info') => {
    const id = toastSeq.current++;
    setToasts((prev) => [...prev.slice(-3), { id, text, kind }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, kind === 'error' ? 5200 : 3200);
  }, []);

  const { prefs, resolvedTheme, hydratePrefs, updatePrefs } = useThemePreferences(toast);
  const handleEnvSettingsRefresh = useCallback((refreshed: SettingsSnapshot) => {
    setSettings((prev) => (prev ? { ...prev, ...refreshed } : refreshed));
  }, []);
  const envInstaller = useEnvInstaller({ onRefreshSettings: handleEnvSettingsRefresh, toast });

  const openMaterialsForCourse = useCallback((courseId: string) => {
    setMaterialsCourseId(courseId);
    setSection('workbench');
    setWbTab('materials');
  }, []);

  const readerWorkspace = useReaderWorkspace({
    notes,
    selectedNoteId,
    setSelectedNoteId,
    activeNote,
    annotations,
    setAnnotations,
    materials,
    readerRef,
    toast,
    onOpenMaterials: openMaterialsForCourse,
  });
  const { clearPendingLocation, hydratePositions } = readerWorkspace;

  const saveSettings = useCallback(
    async <T = unknown>(payload: Record<string, unknown>): Promise<T> => {
      const res = await rpc.call<T>('settings.save', { payload });
      // Controller.save_settings clears scanned _found and RPC clears _last_ready.
      monitor.invalidateReady();
      return res;
    },
    [monitor]
  );

  const mutateAiProfiles = useCallback(async (updater: (current: AISettings) => AISettings): Promise<AISettings> => {
    return aiSaveQueueRef.current.enqueue(async () => {
      const current = aiStateRef.current;
      if (!current) {
        throw new Error('AI 配置尚未加载。');
      }
      const nextAi = updater(current);
      const saved = await saveSettings<{ ai?: AISettings }>({ ai_profiles: nextAi });
      const source = saved?.ai ?? (await rpc.call<SettingsSnapshot>('settings.get')).ai;
      const sanitized = stripTransientAiKeys(source);
      aiStateRef.current = sanitized;
      setSettings((prev) => (prev ? { ...prev, ai: sanitized } : prev));
      return sanitized;
    });
  }, [saveSettings]);

  const refreshCore = useCallback(async () => {
    try {
      const queueEpoch = monitor.getEpoch();
      const [noteList, queueState, attList, anns] = await Promise.all([
        rpc.call<NoteMeta[]>('notes.list'),
        rpc.call<QueueStatus>('status.get'),
        rpc.call<AttentionItem[]>('attention.list'),
        rpc.call<AnnotationItem[]>('annotations.list'),
      ]);
      setNotes(noteList);
      if (queueState && Array.isArray(queueState.jobs)) {
        monitor.applyQueue(queueState, { fromMutation: false, expectedEpoch: queueEpoch });
      }
      setAttention(attList);
      setAnnotations(anns);
      if (rpc.mode === 'demo' && import.meta.env.DEV) {
        void loadDemoHardwareHistory().then((history) => {
          if (history.length > 0) monitor.seedHardware(history);
        });
      }
      setSelectedNoteId((curr) => curr || noteList[0]?.id || '');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [monitor, toast]);

  const refreshMcp = useCallback(async () => {
    try {
      const info = await rpc.call<McpStatusInfo>('mcp.status');
      setMcpStatus(info);
    } catch {
      // Keep previous status if probe fails transiently.
    }
  }, []);

  const installMcp = useCallback(
    async (agentId?: string, label?: string) => {
      if (mcpBusy) return;
      setMcpBusy(true);
      try {
        const info = await rpc.call<McpStatusInfo>('mcp.install', agentId ? { agent: agentId } : {});
        setMcpStatus(info);
        toast(
          label ? `已为 ${label} 接入只读笔记 MCP` : `已接入 ${info.connected_count} 个本机 Agent（只读笔记 MCP）`,
          'success'
        );
      } catch (err) {
        toast(errorMessage(err), 'error');
      } finally {
        setMcpBusy(false);
      }
    },
    [mcpBusy, toast]
  );

  const uninstallMcp = useCallback(
    async (agentId?: string, label?: string) => {
      if (mcpBusy) return;
      setMcpBusy(true);
      try {
        const info = await rpc.call<McpStatusInfo>('mcp.uninstall', agentId ? { agent: agentId } : {});
        setMcpStatus(info);
        toast(label ? `已从 ${label} 移除 iCourseNotes MCP` : '已从本机 Agent 移除 iCourseNotes MCP', 'info');
      } catch (err) {
        toast(errorMessage(err), 'error');
      } finally {
        setMcpBusy(false);
      }
    },
    [mcpBusy, toast]
  );

  useEffect(() => {
    if (section === 'workbench' && wbTab === 'sync') {
      void refreshMcp();
    }
  }, [section, wbTab, refreshMcp]);

  queueSettledRef.current = (event: QueueSettledEvent) => {
    if (event.pausedNow) {
      toast('已安全暂停，检查点已保存', 'info');
    }
    void (async () => {
      try {
        const [noteList, attList] = await Promise.all([
          rpc.call<NoteMeta[]>('notes.list'),
          rpc.call<AttentionItem[]>('attention.list'),
        ]);
        setNotes(noteList);
        setAttention(attList);
        setSelectedNoteId((curr) => curr || noteList[0]?.id || '');
        const currentId = selectedNoteIdRef.current;
        if (currentId && event.notesChanged && currentId.startsWith('local:')) {
          const token = noteLoadGuardRef.current.next();
          const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: currentId });
          if (selectedNoteIdRef.current === currentId && noteLoadGuardRef.current.isCurrent(token)) {
            setActiveNote(refreshed);
          }
        }
      } catch {
        // Ignore transient background refresh errors.
      }
    })();
  };

  const applyQueueResponse = useCallback(
    async (res: unknown, expectedEpoch?: number) => {
      if (res && typeof res === 'object' && Array.isArray((res as QueueStatus).jobs)) {
        monitor.applyQueue(res as QueueStatus, { fromMutation: true, expectedEpoch });
      } else {
        await monitor.refreshStatus();
      }
    },
    [monitor]
  );

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const savedPrefs = await rpc.call<UiPreferences>('ui.get_preferences');
        if (active && savedPrefs) hydratePrefs(savedPrefs);
        const readerState = await rpc.call<ReaderState>('ui.get_reader_state');
        if (active && readerState) {
          hydratePositions(readerState.positions);
          setCourseOrder(readerState.course_order || {});
          if (readerState.last_note) setSelectedNoteId(readerState.last_note);
          if (!readerState.setup_seen) setShowOnboarding(true);
        }
        await refreshCore();
        // Do not eagerly invoke courses.list on startup because the real Python
        // worker contacts Fudan WebVPN. Derive initial courses from local data.
        const [mats, cfg, prm, prof, accs] = await Promise.all([
          rpc.call<Record<string, MaterialFile[]>>('materials.references'),
          rpc.call<SettingsSnapshot>('settings.get'),
          rpc.call<SummaryPromptsSnapshot>('prompts.get'),
          rpc.call<GithubProfile | null>('profile.github'),
          rpc.call<{ accounts: AccountInfo[] }>('accounts.list'),
        ]);
        if (!active) return;
        setMaterials(mats || {});
        setSettings(cfg);
        setPrompts(prm);
        setProfile(prof);
        setAccounts(accs?.accounts || []);
        if (rpc.mode === 'demo') {
          const crs = await rpc.call<CourseItem[]>('courses.list');
          if (active) setCourses(crs || []);
        }
      } catch (err) {
        if (active) toast(errorMessage(err), 'error');
      }
    })();
    return () => {
      active = false;
    };
  }, [hydratePositions, hydratePrefs, refreshCore, toast]);

  useEffect(() => {
    if (!selectedNoteId) {
      noteLoadGuardRef.current.invalidate();
      setActiveNote(null);
      return;
    }
    const token = noteLoadGuardRef.current.next();
    let cancelled = false;
    (async () => {
      try {
        const payload = await rpc.call<NotePayload>('notes.display', { note_id: selectedNoteId });
        if (!cancelled && noteLoadGuardRef.current.isCurrent(token)) {
          setActiveNote(payload);
          void rpc.call('ui.save_reader_state', { last_note: selectedNoteId });
        }
      } catch (err) {
        if (!cancelled && noteLoadGuardRef.current.isCurrent(token)) {
          clearPendingLocation(selectedNoteId);
          toast(errorMessage(err), 'error');
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [clearPendingLocation, selectedNoteId, toast]);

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

  const handleUpdateCourseOrder = useCallback(async (term: string, order: string[]) => {
    setCourseOrder((prev) => ({ ...prev, [term]: order }));
    try {
      await rpc.call('ui.save_reader_state', { course_order: { [term]: order } });
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [toast]);

  const handleScan = useCallback(async () => {
    setScanning(true);
    try {
      await rpc.call('queue.scan');
      const epochAfterScan = monitor.getEpoch();
      const nextQueue = await rpc.call<QueueStatus>('status.get');
      await applyQueueResponse(nextQueue, epochAfterScan);
      toast('已检查最新课程回放', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setScanning(false);
    }
  }, [applyQueueResponse, monitor, toast]);

  // Keep course list populated from local notes when WebVPN courses aren't fetched yet.
  useEffect(() => {
    if (notes.length === 0) return;
    setCourses((prev) => {
      if (prev.length > 0) return prev;
      const map = new Map<string, CourseItem>();
      for (const n of notes) {
        const cid = String(n.course_id);
        if (!map.has(cid)) {
          map.set(cid, { id: cid, title: n.course_title, term: n.term });
        }
      }
      return Array.from(map.values());
    });
  }, [notes]);

  const openCoursePicker = useCallback(async (target: 'scan' | 'local' | 'cloud') => {
    setCoursePickerTarget(target);
    try {
      const fresh = await rpc.call<CourseItem[]>('courses.list');
      if (Array.isArray(fresh) && fresh.length > 0) setCourses(fresh);
    } catch (err) {
      toast(`加载课表失败，已显示本地课程：${errorMessage(err)}`, 'info');
    }
  }, [toast]);

  const handleSync = useCallback(async (opts?: { shareTitles?: boolean; updateSharedTitles?: boolean }) => {
    setSyncing(true);
    try {
      const res = await rpc.call<{ message?: string; partial_failure?: boolean } | null>('sync.notes', {
        share_titles: Boolean(opts?.shareTitles),
        update_shared_titles: Boolean(opts?.updateSharedTitles),
      });
      await refreshCore();
      if (res?.message) {
        toast(res.message, res.partial_failure ? 'error' : 'success');
      } else {
        toast('已同步最新笔记与批注', 'success');
      }
    } catch (err) {
      toast(errorMessage(err), 'error');
    } finally {
      setSyncing(false);
    }
  }, [refreshCore, toast]);

  useShortcuts({
    onSectionNotes: () => setSection('notes'),
    onSectionWorkbench: () => setSection('workbench'),
    onFocusSearch: () => {
      setSection('notes');
      setSidebarOpen(true);
      window.setTimeout(() => searchInputRef.current?.focus(), 60);
    },
    onToggleSidebar: () => setSidebarOpen((v) => !v),
    onOpenSettings: () => {
      setSection('workbench');
      setWbTab('workspace');
    },
    onScan: () => {
      setSection('workbench');
      setWbTab('recognize');
      void handleScan();
    },
    onSync: () => {
      setSection('workbench');
      setWbTab('sync');
      void handleSync();
    },
    onBatchExport: () => setExportOpen(true),
  });

  const reviewCount = notes.filter((n) => isReviewableNote(n)).length;
  const unpushedCount = notes.filter((n) => n.source === 'local' && n.status === 'approved').length;
  const primaryService = settings?.ai.services.find((s) => s.id === settings.ai.primary);

  return (
    <div className="app-shell">
      <TitleBar
        section={section}
        inRecognize={section === 'workbench' && wbTab === 'recognize'}
        onSelectSection={setSection}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((v) => !v)}
        reviewCount={reviewCount}
        monitor={monitor}
        onJumpToRecognize={() => {
          setSection('workbench');
          setWbTab('recognize');
        }}
        attention={attention}
        onAttentionNavigate={(item) => {
          setSection(item.target_section);
          if (item.target_tab) setWbTab(item.target_tab);
          if (item.note_id) readerWorkspace.handleSelectNote(item.note_id);
        }}
        onAttentionAck={async (ids) => {
          try {
            await rpc.call('attention.acknowledge', { ids });
            await refreshCore();
          } catch (err) {
            toast(errorMessage(err), 'error');
          }
        }}
        canReturnPosition={readerWorkspace.canReturnPosition}
        onReturnPosition={readerWorkspace.handleReturnPosition}
        showTocButton={showTocButton}
        onToggleToc={() => readerRef.current?.toggleToc()}
        annotationSummaryOpen={annotationSummaryOpen}
        onToggleAnnotationSummary={() => readerRef.current?.toggleAnnotationsSummary(annotations, '全部标记汇总')}
        annotationsHidden={annotationsHidden}
        onToggleAnnotationsVisible={() => {
          const hidden = readerRef.current?.toggleAnnotationsVisible() ?? false;
          setAnnotationsHidden(hidden);
        }}
        onOpenExport={() => setExportOpen(true)}
        prefs={prefs}
        resolvedTheme={resolvedTheme}
        onUpdatePrefs={(p) => void updatePrefs(p)}
      />

      <main className="app-body">
        <div className={`section-layer ${section === 'notes' ? '' : 'hidden'}`} aria-hidden={section !== 'notes'}>
          <NotesScreen
            notes={notes}
            selectedNoteId={selectedNoteId}
            activeNote={activeNote}
            annotations={annotations}
            profile={profile}
            isDemoMode={rpc.mode === 'demo'}
            sidebarOpen={sidebarOpen}
            sidebarWidth={sidebarWidth}
            onResizeSidebar={setSidebarWidth}
            searchInputRef={searchInputRef}
            searchQuery={searchQuery}
            onSearchChange={setSearchQuery}
            searchMatchIds={searchMatchIds}
            courseOrder={courseOrder}
            onUpdateCourseOrder={(term, order) => void handleUpdateCourseOrder(term, order)}
            onSelectNote={readerWorkspace.handleSelectNote}
            initialPosition={readerWorkspace.initialPosition}
            pendingRequest={readerWorkspace.pendingRequest}
            onConsumePendingRequest={readerWorkspace.consumePendingRequest}
            onReaderReady={readerWorkspace.handleReaderReady}
            onApproveNote={async (note) => {
              // Match reader_view.py: approving while viewing a handout edition first switches back to the original note.
              if (note.handout_edition) {
                const targetId = note.id;
                const token = noteLoadGuardRef.current.next();
                try {
                  const original = await rpc.call<NotePayload>('notes.read', { note_id: targetId });
                  if (selectedNoteIdRef.current === targetId && noteLoadGuardRef.current.isCurrent(token)) {
                    setActiveNote(original);
                    toast('已切换回原始笔记，请核对后再审核通过', 'info');
                  }
                } catch (err) {
                  if (selectedNoteIdRef.current === targetId && noteLoadGuardRef.current.isCurrent(token)) {
                    toast(errorMessage(err), 'error');
                  }
                }
                return;
              }
              setApprovalTarget(note);
            }}
            onTermChange={() => {
              searchGuardRef.current.invalidate();
            }}
            onReprocess={async (noteId, stage) => {
              const target = notes.find((n) => n.id === noteId);
              try {
                await rpc.call('notes.reprocess', {
                  note_id: noteId,
                  stage,
                  version: activeNote?.id === noteId ? activeNote.version : target?.version,
                });
                toast(`已提交「${stage === 'summary' ? '重新生成摘要' : stage === 'figures' ? '重新配图' : '重新理论核验'}」`, 'success');
              } catch (err) {
                toast(errorMessage(err), 'error');
              }
            }}
            onRestoreOriginal={async (noteId) => {
              const token = noteLoadGuardRef.current.next();
              try {
                await rpc.call('materials.restore', { note_id: noteId });
                const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: noteId });
                if (selectedNoteIdRef.current === noteId && noteLoadGuardRef.current.isCurrent(token)) {
                  setActiveNote(refreshed);
                }
                await refreshCore();
                toast('已恢复原始笔记版本', 'success');
              } catch (err) {
                toast(errorMessage(err), 'error');
              }
            }}
            onGoToSync={() => {
              setSection('workbench');
              setWbTab('sync');
            }}
            onOpenWorkspace={() => {
              setSection('workbench');
              setWbTab('workspace');
            }}
            onOpenMaterials={openMaterialsForCourse}
            onAnnotationUpsert={readerWorkspace.handleAnnotationUpsert}
            onAnnotationDelete={readerWorkspace.handleAnnotationDelete}
            onSummaryViewChanged={setAnnotationSummaryOpen}
            onAnnotationsVisibility={setAnnotationsHidden}
            onTocDrawerChange={(active) => setShowTocButton(active)}
            onPosition={readerWorkspace.handlePosition}
            onLookupRelated={readerWorkspace.handleLookupRelated}
            onOpenRelatedTarget={readerWorkspace.handleOpenRelatedTarget}
            onOpenAnnotationTarget={readerWorkspace.handleOpenAnnotationTarget}
            onHandoutClick={readerWorkspace.handleHandoutClick}
            onExportAnnotationSummary={async (payload) => {
              try {
                const outcome = await executeAnnotationSummaryExport(payload, {
                  callRpc: (method, params) => rpc.call(method, params),
                  saveFile: native.saveFile,
                  exportAnnotationSummaryPdf: native.exportAnnotationSummaryPdf,
                });
                if (outcome) toast(outcome.text, outcome.kind);
              } catch (err) {
                toast(errorMessage(err), 'error');
              }
            }}
            theme={resolvedTheme}
            surface={prefs.surface}
            accent={prefs.accent}
            scale={prefs.scale}
            readerRef={readerRef}
          />
        </div>

        {section === 'workbench' && (
          <div className="section-layer">
            <WorkbenchScreen
              activeTab={wbTab}
              onSelectTab={setWbTab}
              monitor={monitor}
              unpushedCount={unpushedCount}
              profile={profile}
              workspaceMode={settings?.workspace_mode}
            >
              {wbTab === 'recognize' && (
                <RecognizeTab
                  monitor={monitor}
                  primaryModelName={primaryService?.model || '未配置默认模型'}
                  workspaceMode={settings?.workspace_mode}
                  scanning={scanning}
                  onScan={() => void handleScan()}
                  onOpenCoursePicker={() => void openCoursePicker('scan')}
                  onImportAudio={async () => {
                    try {
                      const files = await native.pickFiles({
                        title: '选择本地音视频文件',
                        extensions: ['wav', 'mp3', 'm4a', 'aac', 'flac', 'mp4', 'mkv'],
                      });
                      const path = files[0] || (rpc.mode === 'demo' ? 'demo-lecture.mp3' : '');
                      if (!path) return;
                      const res = await rpc.call('queue.enqueue_file', {
                        path,
                        title: path.split(/[\\/]/).pop() || '本地音频',
                      });
                      await applyQueueResponse(res);
                      toast('已加入本地识别队列', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onEnqueue={async (lectureIds) => {
                    try {
                      const res = await rpc.call('queue.enqueue', { lecture_ids: lectureIds });
                      await applyQueueResponse(res);
                      toast(`已将 ${lectureIds.length} 讲加入识别队列`, 'success');
                    } catch (err) {
                      toast(String(err), 'error');
                    }
                  }}
                  onPause={async () => {
                    try {
                      const res = await rpc.call('queue.pause');
                      await applyQueueResponse(res);
                      toast('已请求在当前分块完成后暂停', 'info');
                    } catch (err) {
                      toast(String(err), 'error');
                    }
                  }}
                  onResume={async () => {
                    try {
                      const res = await rpc.call('queue.resume');
                      await applyQueueResponse(res);
                      toast('识别队列已继续', 'success');
                    } catch (err) {
                      if (isReviewBlockedError(err)) {
                        const jobs = monitor.getQueue().jobs;
                        const blocked = jobs.filter((j) => j.review_blocked).map((j) => j.id);
                        setBlockedReviewIds(
                          blocked.length > 0 ? blocked : jobs.filter((j) => j.status === 'failed').map((j) => j.id)
                        );
                      } else {
                        toast(errorMessage(err), 'error');
                      }
                    }
                  }}
                  onOpenMaterials={(cid) => {
                    setMaterialsCourseId(cid);
                    setWbTab('materials');
                  }}
                  onGoToNote={(noteId) => {
                    readerWorkspace.handleSelectNote(noteId);
                    setSection('notes');
                  }}
                />
              )}

              {wbTab === 'sync' && (
                <SyncTab
                  monitor={monitor}
                  workspaceMode={settings?.workspace_mode}
                  repository={settings?.repository || 'Lucasuiii/iCourseNotes'}
                  notes={notes}
                  syncing={syncing}
                  mcpStatus={mcpStatus}
                  mcpBusy={mcpBusy}
                  onRefreshMcp={() => void refreshMcp()}
                  onInstallMcp={(agentId, label) => void installMcp(agentId, label)}
                  onUninstallMcp={(agentId, label) => void uninstallMcp(agentId, label)}
                  onSyncNotes={(opts) => void handleSync(opts)}
                  onOpenBatchReview={() => setBatchReviewOpen(true)}
                  onOpenCompare={async (noteId) => {
                    try {
                      const cmp = await rpc.call<RemoteComparison>('sync.compare_remote', { note_id: noteId });
                      setPublishCompare(cmp);
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onBatchPublish={async (noteIds) => {
                    try {
                      const comparisons = await Promise.all(
                        noteIds.map((nid) => rpc.call<RemoteComparison>('sync.compare_remote', { note_id: nid }))
                      );
                      const conflicted = comparisons.find((c) => c.conflict || c.remote_deleted);
                      if (conflicted) {
                        toast(`「${conflicted.title}」存在远端冲突，请先逐条检查对比`, 'error');
                        setPublishCompare(conflicted);
                        return;
                      }
                      const requests = comparisons.map((c) => ({
                        note_id: c.note_id,
                        expected_sha256: c.local_sha,
                      }));
                      const res = await rpc.call<{ results?: PublishManyItemResult[] }>('sync.publish_many', { requests });
                      const summary = summarizePublishMany(res?.results, notes);
                      await refreshCore();
                      const currentId = selectedNoteIdRef.current;
                      if (currentId && summary.succeededIds.includes(currentId)) {
                        const token = noteLoadGuardRef.current.next();
                        const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: currentId });
                        if (selectedNoteIdRef.current === currentId && noteLoadGuardRef.current.isCurrent(token)) {
                          setActiveNote(refreshed);
                        }
                      }
                      toast(summary.message, summary.kind);
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onOpenLocalTitles={async () => {
                    try {
                      const rows = await rpc.call<LocalTitleItem[]>('sync.local_titles');
                      setLocalTitles(rows || []);
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onGoToNote={(noteId) => {
                    readerWorkspace.handleSelectNote(noteId);
                    setSection('notes');
                  }}
                />
              )}

              {wbTab === 'materials' && (
                <MaterialsView
                  courses={courses}
                  notes={notes}
                  materials={materials}
                  initialCourseId={materialsCourseId}
                  onAddPdf={async (cid) => {
                    try {
                      const files = await native.pickFiles({ title: '选择课程参考 PDF', extensions: ['pdf'] });
                      const existing = materials[cid] || [];
                      const filePath = files[0] || (rpc.mode === 'demo' ? `示例讲义-${existing.length + 1}.pdf` : '');
                      if (!filePath) return;
                      const res = await rpc.call<{ references: Record<string, MaterialFile[]>; added?: boolean }>('materials.add', {
                        course: cid,
                        path: filePath,
                      });
                      if (res.references) setMaterials(res.references);
                      toast(res.added === false ? '该 PDF 已在课程资料列表中' : '已添加课程 PDF 引用', res.added === false ? 'info' : 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onRemovePdf={async (cid, fileId) => {
                    try {
                      const next = (materials[cid] || []).filter((f) => f.id !== fileId);
                      const res = await rpc.call<{ references: Record<string, MaterialFile[]> }>('materials.save', {
                        course: cid,
                        files: next,
                      });
                      setMaterials((prev) => res.references || { ...prev, [cid]: next });
                      toast('已移除 PDF 引用', 'info');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onPolish={async (params) => {
                    const refFile = (materials[params.courseId] || []).find((f) => f.id === params.fileId);
                    if (!refFile) {
                      toast('未找到所选参考 PDF', 'error');
                      return;
                    }
                    try {
                      const numbers =
                        params.pageMode === 'manual'
                          ? params.pageRange
                              .split(/[,，]/)
                              .flatMap((part) => {
                                const m = part.trim().match(/^(\d+)(?:\s*[-–]\s*(\d+))?$/);
                                if (!m) return [];
                                const start = Number(m[1]);
                                const end = Number(m[2] || m[1]);
                                return Array.from({ length: Math.max(0, end - start + 1) }, (_, i) => start + i);
                              })
                          : [];
                      const handoutApi = resolveHandoutDestination(settings?.ai);
                      const plan = {
                        course: params.courseId,
                        file: { id: refFile.id, path: refFile.path, digest: refFile.digest },
                        numbers,
                        textOnly: params.textOnly,
                        instructions: params.instructions,
                        api: handoutApi || {},
                      };
                      for (const nid of params.noteIds) {
                        await rpc.call('materials.generate', { note_id: nid, plan });
                      }
                      await refreshCore();
                      toast(`已为 ${params.noteIds.length} 讲生成讲义补充版本`, 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onRestoreNote={async (nid) => {
                    try {
                      await rpc.call('materials.restore', { note_id: nid });
                      await refreshCore();
                      toast('已恢复原文版本', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                />
              )}

              {wbTab === 'ai' && settings && (
                <AIServicesView
                  ai={settings.ai}
                  agyAvailable={settings.agy_available}
                  agyEnabled={settings.agy_enabled}
                  agyModel={settings.agy_model}
                  localCliAgents={settings.local_cli_agents}
                  onToggleAgy={async (enabled) => {
                    try {
                      await saveSettings({ agy_enabled: enabled });
                      setSettings((prev) => (prev ? { ...prev, agy_enabled: enabled } : prev));
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onChangeAgyModel={async (model) => {
                    try {
                      await saveSettings({ agy_model: model });
                      setSettings((prev) => (prev ? { ...prev, agy_model: model } : prev));
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onEditService={(srv) => setServiceEditor({ open: true, initial: srv })}
                  onQuickAddLocal={(kind, label) =>
                    setServiceEditor({ open: true, presetKind: kind, presetName: `${label}（本机 CLI）` })
                  }
                  onDeleteService={async (id) => {
                    try {
                      await mutateAiProfiles((current) => removeServiceFromAi(current, id));
                      toast('已删除服务配置', 'info');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onSetPrimary={async (id) => {
                    try {
                      await mutateAiProfiles((current) => ({ ...current, primary: id }));
                      toast('已切换默认 AI 服务', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onSetTaskRoute={async (task: AITaskKey, patch: { service?: string; model?: string }) => {
                    try {
                      await mutateAiProfiles((current) => {
                        const nextTasks = { ...(current.tasks || {}) };
                        const cleanService = patch.service?.trim() || '';
                        const cleanModel = patch.model?.trim() || '';
                        if (!cleanService && !cleanModel) {
                          delete nextTasks[task];
                        } else {
                          nextTasks[task] = {
                            ...(cleanService ? { service: cleanService } : {}),
                            ...(cleanModel ? { model: cleanModel } : {}),
                          };
                        }
                        return { ...current, tasks: nextTasks };
                      });
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                />
              )}

              {wbTab === 'courses' && settings && (
                <CourseSubscriptionsView
                  settings={settings}
                  onSaveLocal={async (mode, ids) => {
                    try {
                      await saveSettings({ local_course_mode: mode, COURSE_IDS: ids });
                      setSettings((prev) => (prev ? { ...prev, local_course_mode: mode, course_ids: ids } : prev));
                      toast('已保存本机课程订阅', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onSaveCloud={async (ids) => {
                    try {
                      await rpc.call('settings.update_cloud', { repo: settings.repository, ids });
                      setSettings((prev) => (prev ? { ...prev, cloud_courses: ids } : prev));
                      toast('已同步云端 COURSE_IDS', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onOpenCoursePicker={(target) => void openCoursePicker(target)}
                />
              )}

              {wbTab === 'prompts' && prompts && (
                <SummaryStylesView
                  prompts={prompts}
                  courses={courses}
                  onSave={async (next) => {
                    try {
                      const saved = await rpc.call<SummaryPromptsSnapshot>('prompts.save', { payload: next });
                      setPrompts(saved);
                      toast('已保存摘要风格与课程指令', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                />
              )}

              {wbTab === 'workspace' && settings && (
                <AccountWorkspaceView
                  settings={settings}
                  accounts={accounts}
                  onSaveWorkspace={async (payload) => {
                    try {
                      await saveSettings(payload);
                      const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
                      setSettings(refreshed);
                      toast('已加密保存工作区设置', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onImportProject={async (dir) => {
                    try {
                      await rpc.call('settings.import_project', { path: dir });
                      monitor.invalidateReady();
                      const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
                      setSettings(refreshed);
                      toast('已导入项目配置', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onCreateAccount={async (name) => {
                    try {
                      const acc = await rpc.call<AccountInfo>('accounts.create', { name });
                      setAccounts((prev) => [...prev, acc]);
                      toast(`已创建本机账号「${acc.name}」`, 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                />
              )}

              {wbTab === 'campus' && settings && (
                <CampusAccountView
                  settings={settings}
                  onSaveCampus={async (payload) => {
                    try {
                      await saveSettings(payload);
                      const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
                      setSettings(refreshed);
                      toast('已加密保存校园账号凭据', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                      throw err;
                    }
                  }}
                  onOpenEnrollment={(stuid) => setEnrollmentStuid(stuid)}
                />
              )}

              {wbTab === 'environment' && settings && (
                <LocalEnvView
                  settings={settings}
                  activeTasks={envInstaller.activeTasks}
                  progressByTask={envInstaller.progressByTask}
                  taskErrors={envInstaller.taskErrors}
                  elapsedByTask={envInstaller.elapsedByTask}
                  onClearTaskError={envInstaller.clearTaskError}
                  onRefreshDoctor={async () => {
                    const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
                    setSettings((prev) => (prev ? { ...prev, ...refreshed } : refreshed));
                    toast('已完成本机环境检查', 'success');
                  }}
                  onInstallCuda={envInstaller.installCuda}
                  onInstallFfmpeg={envInstaller.installFfmpeg}
                  onPrepareModel={envInstaller.prepareModel}
                  onSavePath={async (key, path) => {
                    await saveSettings({ [key]: path });
                    const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
                    setSettings((prev) => (prev ? { ...prev, ...refreshed } : refreshed));
                    toast(path ? '已更新模型路径' : '已恢复默认缓存路径', 'success');
                  }}
                  onCopyReport={async () => {
                    try {
                      const report = JSON.stringify(
                        {
                          gpu: settings.gpu,
                          missing: settings.missing,
                          cuda_env: settings.cuda_env,
                          ffmpeg_ready: Boolean(settings.ffmpeg_path) || !settings.missing.includes('ffmpeg'),
                          repository: settings.repository,
                          mode: rpc.mode,
                        },
                        null,
                        2
                      );
                      await navigator.clipboard?.writeText(report);
                      toast('已复制脱敏诊断报告', 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                />
              )}

              {wbTab === 'about' && (
                <AboutFeaturesView
                  prefs={prefs}
                  repository={settings?.repository || 'Lucasuiii/iCourseNotes'}
                  onUpdatePrefs={(p) => void updatePrefs(p)}
                />
              )}
            </WorkbenchScreen>
          </div>
        )}
      </main>

      {approvalTarget && (
        <ApprovalModal
          note={approvalTarget}
          onClose={() => setApprovalTarget(null)}
          onConfirm={async () => {
            const approvedId = approvalTarget.id;
            const approvedVersion = approvalTarget.version;
            try {
              await rpc.call('notes.approve', { note_id: approvedId, version: approvedVersion });
              setApprovalTarget(null);
              await refreshCore();
              if (selectedNoteIdRef.current === approvedId) {
                const token = noteLoadGuardRef.current.next();
                const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: approvedId });
                if (selectedNoteIdRef.current === approvedId && noteLoadGuardRef.current.isCurrent(token)) {
                  setActiveNote(refreshed);
                }
              }
              toast('已审核通过，可前往工作台推送', 'success');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {exportOpen && (() => {
        const currentNoteMeta = notes.find((n) => n.id === selectedNoteId) || null;
        return (
          <ExportModal
            currentNote={currentNoteMeta}
            notes={notes}
            defaultIncludeAnnotations={prefs.export_annotations}
            onClose={() => setExportOpen(false)}
            onExport={async (opts) => {
              try {
                const outcome = await executeNoteExport(opts, notes, currentNoteMeta, {
                  callRpc: (method, params) => rpc.call(method, params),
                  saveFile: native.saveFile,
                  pickDirectory: native.pickDirectory,
                  exportNotePdf: native.exportNotePdf,
                  exportBatchPdf: native.exportBatchPdf,
                  exportMergedPdf: native.exportMergedPdf,
                  exportAnnotationSummaryPdf: native.exportAnnotationSummaryPdf,
                });
                if (outcome) {
                  setExportOpen(false);
                  toast(outcome.text, outcome.kind);
                }
              } catch (err) {
                toast(errorMessage(err), 'error');
              }
            }}
          />
        );
      })()}

      {publishCompare && (
        <PublishModal
          comparison={publishCompare}
          onClose={() => setPublishCompare(null)}
          onKeepRemote={async () => {
            try {
              await rpc.call('sync.keep_remote', {
                note_id: publishCompare.note_id,
                remote_sha256: publishCompare.remote_sha,
              });
              setPublishCompare(null);
              await refreshCore();
              toast('已保留云端版本', 'info');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
          onDryRun={async ({ overwrite }) => {
            try {
              const res = await rpc.call<{ message?: string }>('sync.publish', {
                note_id: publishCompare.note_id,
                overwrite_sha256: overwrite ? publishCompare.remote_sha : undefined,
                expected_sha256: publishCompare.local_sha,
                dry_run: true,
              });
              toast(res?.message || '推送前检查通过', 'success');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
          onPublish={async ({ overwrite }) => {
            try {
              await rpc.call('sync.publish', {
                note_id: publishCompare.note_id,
                overwrite_sha256: overwrite ? publishCompare.remote_sha : undefined,
                expected_sha256: publishCompare.local_sha,
              });
              setPublishCompare(null);
              await refreshCore();
              toast('已推送到 GitHub data 分支', 'success');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {batchReviewOpen && (
        <BatchReviewModal
          notes={notes.filter((n) => isReviewableNote(n))}
          onClose={() => setBatchReviewOpen(false)}
          onApprove={async (ids) => {
            const versions = Object.fromEntries(ids.map((id) => [id, notes.find((n) => n.id === id)?.version || '']));
            try {
              const skipped = await rpc.call<string[]>('notes.approve_many', { versions });
              const summary = summarizeApproveMany(ids, skipped, notes);
              setBatchReviewOpen(false);
              await refreshCore();
              const currentId = selectedNoteIdRef.current;
              if (currentId && summary.succeededIds.includes(currentId)) {
                const token = noteLoadGuardRef.current.next();
                const refreshed = await rpc.call<NotePayload>('notes.display', { note_id: currentId });
                if (selectedNoteIdRef.current === currentId && noteLoadGuardRef.current.isCurrent(token)) {
                  setActiveNote(refreshed);
                }
              }
              toast(summary.message, summary.kind);
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {localTitles && (
        <LocalTitlesModal
          items={localTitles}
          onClose={() => setLocalTitles(null)}
          onSave={async (subId, topic) => {
            await rpc.call('sync.save_local_title', { sub_id: subId, topic });
            const [rows] = await Promise.all([
              rpc.call<LocalTitleItem[]>('sync.local_titles'),
              refreshCore(),
            ]);
            setLocalTitles(rows || []);
            toast('已更新本机课次标题', 'success');
          }}
        />
      )}

      {coursePickerTarget && settings && (
        <CoursePickerModal
          title={
            coursePickerTarget === 'scan'
              ? '本学期临时扫描课程'
              : coursePickerTarget === 'cloud'
              ? '选择云端订阅课程'
              : '选择本机订阅课程'
          }
          courses={courses}
          selectedIds={
            (coursePickerTarget === 'cloud' ? settings.cloud_courses : settings.course_ids)
              .split(',')
              .map((s) => s.trim())
              .filter(Boolean)
          }
          onClose={() => setCoursePickerTarget(null)}
          onConfirm={async (ids) => {
            const joined = ids.join(',');
            const target = coursePickerTarget;
            try {
              if (target === 'scan') {
                await rpc.call('queue.scan', { course_ids: ids });
                const epochAfterScan = monitor.getEpoch();
                const nextQueue = await rpc.call<QueueStatus>('status.get');
                await applyQueueResponse(nextQueue, epochAfterScan);
                setCoursePickerTarget(null);
                toast(`已扫描 ${ids.length} 门选定课程`, 'success');
              } else if (target === 'cloud') {
                await rpc.call('settings.update_cloud', { repo: settings.repository, ids: joined });
                setSettings((prev) => (prev ? { ...prev, cloud_courses: joined } : prev));
                setCoursePickerTarget(null);
                toast('已更新云端订阅课程', 'success');
              } else {
                await saveSettings({ local_course_mode: 'custom', COURSE_IDS: joined });
                setSettings((prev) => (prev ? { ...prev, local_course_mode: 'custom', course_ids: joined } : prev));
                setCoursePickerTarget(null);
                toast('已更新本机订阅课程', 'success');
              }
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {serviceEditor.open && settings && (
        <ServiceEditorModal
          initial={serviceEditor.initial}
          presetKind={serviceEditor.presetKind}
          presetName={serviceEditor.presetName}
          localCliAgents={settings.local_cli_agents}
          onClose={() => setServiceEditor({ open: false })}
          onSave={async (srv) => {
            await mutateAiProfiles((current) => {
              const exists = current.services.some((s) => s.id === srv.id);
              const nextServices = exists
                ? current.services.map((s) => (s.id === srv.id ? srv : s))
                : [...current.services, srv];
              const nextPrimary = current.primary || srv.id;
              return { ...current, primary: nextPrimary, services: nextServices };
            });
            setServiceEditor({ open: false });
            toast('已保存 AI 服务配置', 'success');
          }}
        />
      )}

      {enrollmentStuid !== null && (
        <EnrollmentModal
          stuid={enrollmentStuid}
          onClose={() => setEnrollmentStuid(null)}
          onComplete={async () => {
            try {
              monitor.invalidateReady();
              const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
              setSettings(refreshed);
              toast('动态口令已绑定并加密保存', 'success');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {blockedReviewIds && (
        <ReviewBlockedModal
          jobIds={blockedReviewIds}
          onClose={() => setBlockedReviewIds(null)}
          onConfirm={async () => {
            const ids = blockedReviewIds;
            setBlockedReviewIds(null);
            try {
              const res = await rpc.call('queue.resume', { confirmed_review_ids: ids });
              await applyQueueResponse(res);
              toast('已确认并继续队列', 'success');
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      {showOnboarding && (
        <OnboardingModal
          onFinish={async () => {
            setShowOnboarding(false);
            try {
              await rpc.call('ui.save_reader_state', { setup_seen: true });
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
          onGoSettings={async () => {
            setShowOnboarding(false);
            setSection('workbench');
            setWbTab('workspace');
            try {
              await rpc.call('ui.save_reader_state', { setup_seen: true });
            } catch (err) {
              toast(errorMessage(err), 'error');
            }
          }}
        />
      )}

      <ToastStack toasts={toasts} />
    </div>
  );
}
