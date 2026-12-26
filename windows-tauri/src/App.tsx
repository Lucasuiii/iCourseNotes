import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
import { RecognizeTab } from './components/RecognizeTab';
import { SyncTab } from './components/SyncTab';
import { TitleBar } from './components/TitleBar';
import { ToastStack } from './components/ToastStack';
import { useEnvInstaller } from './hooks/useEnvInstaller';
import { useNoteActions } from './hooks/useNoteActions';
import { useNotesSidebar } from './hooks/useNotesSidebar';
import { useReaderWorkspace } from './hooks/useReaderWorkspace';
import { useRecognitionActions } from './hooks/useRecognitionActions';
import { useShortcuts } from './hooks/useShortcuts';
import { useSyncWorkspace } from './hooks/useSyncWorkspace';
import { useThemePreferences } from './hooks/useThemePreferences';
import { useDesktopUpdates } from './hooks/useDesktopUpdates';
import { useWorkspaceSettings } from './hooks/useWorkspaceSettings';
import { resolveHandoutDestination } from './lib/aiContract';
import { executeAnnotationSummaryExport, executeNoteExport } from './lib/exportActions';
import { errorMessage, loadDemoHardwareHistory, native, rpc } from './lib/ipc';
import {
  isReviewableNote,
  sortCoursesByOrder,
} from './lib/notesUtils';
import {
  type QueueSettledEvent,
  RecognitionMonitor,
} from './lib/recognitionMonitor';
import type {
  AccountInfo,
  AIServiceProfile,
  AnnotationItem,
  AppSection,
  AttentionItem,
  CourseItem,
  GithubProfile,
  MaterialFile,
  NoteMeta,
  NotePayload,
  QueueStatus,
  ReaderState,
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
import { SummaryStylesView } from './views/SummaryStylesView';
import { WorkbenchScreen } from './views/WorkbenchScreen';

export default function App() {
  const [section, setSection] = useState<AppSection>('notes');
  const [wbTab, setWbTab] = useState<WorkbenchTab>('recognize');
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [sidebarWidth, setSidebarWidth] = useState(252);

  const [notes, setNotes] = useState<NoteMeta[]>([]);
  const [selectedNoteId, setSelectedNoteId] = useState('');
  const [activeNote, setActiveNote] = useState<NotePayload | null>(null);
  const [annotations, setAnnotations] = useState<AnnotationItem[]>([]);
  const [annotationSummaryOpen, setAnnotationSummaryOpen] = useState(false);
  const [annotationsHidden, setAnnotationsHidden] = useState(false);
  const [showTocButton, setShowTocButton] = useState(false);

  const [attention, setAttention] = useState<AttentionItem[]>([]);
  const [materials, setMaterials] = useState<Record<string, MaterialFile[]>>({});
  const [materialsCourseId, setMaterialsCourseId] = useState<string | undefined>(undefined);
  const [courses, setCourses] = useState<CourseItem[]>([]);
  const [prompts, setPrompts] = useState<SummaryPromptsSnapshot | null>(null);
  const [profile, setProfile] = useState<GithubProfile | null>(null);

  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const [exportOpen, setExportOpen] = useState(false);
  const [coursePickerTarget, setCoursePickerTarget] = useState<'scan' | 'local' | 'cloud' | null>(null);
  const [serviceEditor, setServiceEditor] = useState<{
    open: boolean;
    initial?: AIServiceProfile;
    presetKind?: AIServiceProfile['kind'];
    presetName?: string;
  }>({ open: false });
  const [enrollmentStuid, setEnrollmentStuid] = useState<string | null>(null);
  const [showOnboarding, setShowOnboarding] = useState(false);

  const readerRef = useRef<ReaderFrameHandle | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const selectedNoteIdRef = useRef(selectedNoteId);
  selectedNoteIdRef.current = selectedNoteId;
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
  const {
    searchQuery,
    setSearchQuery,
    searchMatchIds,
    courseOrder,
    hydrateCourseOrder,
    handleTermChange,
    handleUpdateCourseOrder,
  } = useNotesSidebar({ toast });
  const invalidateReady = useCallback(() => {
    monitor.invalidateReady();
  }, [monitor]);

  const updates = useDesktopUpdates(toast);
  const workspaceSettings = useWorkspaceSettings({ invalidateReady, toast });
  const {
    settings,
    accounts,
    hydrateSettings,
    hydrateAccounts,
    mergeEnvSettings,
  } = workspaceSettings;

  const envInstaller = useEnvInstaller({ onRefreshSettings: mergeEnvSettings, toast });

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
  const { clearPendingLocation, handleSelectNote, hydratePositions } = readerWorkspace;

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

  const noteActions = useNoteActions({
    notes,
    selectedNoteId,
    activeNote,
    setActiveNote,
    clearPendingLocation,
    refreshCore,
    toast,
  });
  const { refreshActiveNoteIfCurrent } = noteActions;

  const recognition = useRecognitionActions({ monitor, toast });
  const syncWorkspace = useSyncWorkspace({
    active: section === 'workbench' && wbTab === 'sync',
    notes,
    refreshCore,
    refreshActiveNoteIfCurrent,
    toast,
  });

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
          await refreshActiveNoteIfCurrent([currentId]);
        }
      } catch {
        // Ignore transient background refresh errors.
      }
    })();
  };

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const savedPrefs = await rpc.call<UiPreferences>('ui.get_preferences');
        if (active && savedPrefs) hydratePrefs(savedPrefs);
        const readerState = await rpc.call<ReaderState>('ui.get_reader_state');
        if (active && readerState) {
          hydratePositions(readerState.positions);
          hydrateCourseOrder(readerState.course_order);
          if (readerState.last_note) setSelectedNoteId(readerState.last_note);
          if (!readerState.setup_seen) setShowOnboarding(true);
        }
        await refreshCore();
        // Do not eagerly invoke courses.list on startup because the real Python
        // worker contacts Fudan WebVPN. Derive initial courses from local data.
        const [mats, cfg, prm, prof, accs] = await Promise.all([
          rpc.call<Record<string, MaterialFile[]>>('materials.references'),
          rpc.call<SettingsSnapshot>('settings.get', { fast: true }),
          rpc.call<SummaryPromptsSnapshot>('prompts.get'),
          rpc.call<GithubProfile | null>('profile.github'),
          rpc.call<{ accounts: AccountInfo[] }>('accounts.list'),
        ]);
        if (!active) return;
        setMaterials(mats || {});
        hydrateSettings(cfg);
        setPrompts(prm);
        setProfile(prof);
        hydrateAccounts(accs?.accounts || []);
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
  }, [hydrateAccounts, hydrateCourseOrder, hydratePositions, hydratePrefs, hydrateSettings, refreshCore, toast]);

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

  const openNoteFromWorkbench = useCallback(
    (noteId: string) => {
      handleSelectNote(noteId);
      setSection('notes');
    },
    [handleSelectNote]
  );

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
      void recognition.scanQueue();
    },
    onSync: () => {
      setSection('workbench');
      setWbTab('sync');
      void syncWorkspace.syncNotes();
    },
    onBatchExport: () => setExportOpen(true),
  });

  const orderedCourses = useMemo(
    () => sortCoursesByOrder(courses, courseOrder),
    [courses, courseOrder]
  );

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
            onApproveNote={noteActions.handleApproveNote}
            onTermChange={handleTermChange}
            onReprocess={noteActions.handleReprocess}
            onRestoreOriginal={noteActions.handleRestoreOriginal}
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
                  recognition={recognition}
                  primaryModelName={primaryService?.model || '未配置默认模型'}
                  workspaceMode={settings?.workspace_mode}
                  onOpenCoursePicker={() => void openCoursePicker('scan')}
                  onOpenMaterials={openMaterialsForCourse}
                  onGoToNote={openNoteFromWorkbench}
                />
              )}

              {wbTab === 'sync' && (
                <SyncTab
                  monitor={monitor}
                  sync={syncWorkspace}
                  workspaceMode={settings?.workspace_mode}
                  repository={settings?.repository || 'Lucasuiii/iCourseNotes'}
                  notes={notes}
                  onGoToNote={openNoteFromWorkbench}
                />
              )}

              {wbTab === 'materials' && (
                <MaterialsView
                  courses={orderedCourses}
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
                      const handoutApi = resolveHandoutDestination(settings?.ai);
                      const plan = {
                        course: params.courseId,
                        file: { id: refFile.id, path: refFile.path, digest: refFile.digest },
                        ...(params.pageMode === 'manual' ? { page_range: params.pageRange } : { numbers: [] }),
                        textOnly: params.textOnly,
                        instructions: params.instructions,
                        api: handoutApi || {},
                      };
                      for (const nid of params.noteIds) {
                        await rpc.call('materials.generate', { note_id: nid, plan });
                      }
                      await refreshCore();
                      await refreshActiveNoteIfCurrent(params.noteIds);
                      toast(`已为 ${params.noteIds.length} 讲生成讲义补充版本`, 'success');
                    } catch (err) {
                      toast(errorMessage(err), 'error');
                    }
                  }}
                  onRestoreNote={noteActions.handleRestoreOriginal}
                />
              )}

              {wbTab === 'ai' && settings && (
                <AIServicesView
                  ai={settings.ai}
                  agyAvailable={settings.agy_available}
                  agyEnabled={settings.agy_enabled}
                  agyModel={settings.agy_model}
                  localCliAgents={settings.local_cli_agents}
                  onToggleAgy={workspaceSettings.toggleAgy}
                  onChangeAgyModel={workspaceSettings.changeAgyModel}
                  onEditService={(srv) => setServiceEditor({ open: true, initial: srv })}
                  onQuickAddLocal={(kind, label) =>
                    setServiceEditor({ open: true, presetKind: kind, presetName: `${label}（本机 CLI）` })
                  }
                  onDeleteService={workspaceSettings.deleteService}
                  onSetPrimary={workspaceSettings.setPrimaryService}
                  onSetTaskRoute={workspaceSettings.setTaskRoute}
                />
              )}

              {wbTab === 'courses' && settings && (
                <CourseSubscriptionsView
                  settings={settings}
                  onSaveLocal={(mode, ids) => workspaceSettings.saveLocalSubscriptions(mode, ids)}
                  onSaveCloud={(ids) => workspaceSettings.saveCloudSubscriptions(ids)}
                  onOpenCoursePicker={(target) => void openCoursePicker(target)}
                />
              )}

              {wbTab === 'prompts' && prompts && (
                <SummaryStylesView
                  prompts={prompts}
                  courses={orderedCourses}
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
                  onSaveWorkspace={workspaceSettings.saveWorkspace}
                  onImportProject={workspaceSettings.importProject}
                  onCreateAccount={workspaceSettings.createAccount}
                />
              )}

              {wbTab === 'campus' && settings && (
                <CampusAccountView
                  settings={settings}
                  onSaveCampus={workspaceSettings.saveCampus}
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
                  onRefreshDoctor={workspaceSettings.refreshDoctor}
                  onInstallCuda={envInstaller.installCuda}
                  onInstallFfmpeg={envInstaller.installFfmpeg}
                  onPrepareModel={envInstaller.prepareModel}
                  onSavePath={workspaceSettings.saveEnvPath}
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
                  updates={updates}
                  prefs={prefs}
                  repository={settings?.repository || 'Lucasuiii/iCourseNotes'}
                  onUpdatePrefs={(p) => void updatePrefs(p)}
                />
              )}
            </WorkbenchScreen>
          </div>
        )}
      </main>

      {noteActions.approvalTarget && (
        <ApprovalModal
          note={noteActions.approvalTarget}
          onClose={noteActions.closeApproval}
          onConfirm={noteActions.confirmApproval}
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

      {syncWorkspace.publishCompare && (
        <PublishModal
          comparison={syncWorkspace.publishCompare}
          onClose={syncWorkspace.closeCompare}
          onKeepRemote={syncWorkspace.keepRemote}
          onDryRun={syncWorkspace.dryRunPublish}
          onPublish={syncWorkspace.confirmPublish}
        />
      )}

      {syncWorkspace.batchReviewOpen && (
        <BatchReviewModal
          notes={notes.filter((n) => isReviewableNote(n))}
          onClose={syncWorkspace.closeBatchReview}
          onApprove={syncWorkspace.approveMany}
        />
      )}

      {syncWorkspace.localTitles && (
        <LocalTitlesModal
          items={syncWorkspace.localTitles}
          onClose={syncWorkspace.closeLocalTitles}
          onSave={syncWorkspace.saveLocalTitle}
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
          courses={orderedCourses}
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
            if (target === 'scan') {
              try {
                const ok = await recognition.scanQueue(ids);
                if (ok) setCoursePickerTarget(null);
              } catch (err) {
                toast(errorMessage(err), 'error');
              }
            } else if (target === 'cloud') {
              const ok = await workspaceSettings.saveCloudSubscriptions(joined, '已更新云端订阅课程');
              if (ok) setCoursePickerTarget(null);
            } else {
              const ok = await workspaceSettings.saveLocalSubscriptions('custom', joined, '已更新本机订阅课程');
              if (ok) setCoursePickerTarget(null);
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
            await workspaceSettings.saveService(srv);
            setServiceEditor({ open: false });
          }}
        />
      )}

      {enrollmentStuid !== null && (
        <EnrollmentModal
          stuid={enrollmentStuid}
          onClose={() => setEnrollmentStuid(null)}
          onComplete={workspaceSettings.completeEnrollment}
        />
      )}

      {recognition.blockedReviewIds && (
        <ReviewBlockedModal
          jobIds={recognition.blockedReviewIds}
          onClose={recognition.dismissBlockedReview}
          onConfirm={recognition.confirmBlockedReview}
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
