import { useEffect, useRef, useState } from 'react';
import {
  Check,
  FileText,
  Highlighter,
  ListTree,
  MessageCircleQuestion,
  Minus,
  PanelLeft,
  Share,
  Square,
  Undo2,
  X,
} from 'lucide-react';
import { native } from '../lib/ipc';
import { type RecognitionMonitor, useRunningSummary } from '../lib/recognitionMonitor';
import { SCALE_PRESETS } from '../lib/theme';
import type { AppSection, AttentionItem, UiPreferences } from '../lib/types';
import { AppearancePopover } from './AppearancePopover';
import { AttentionPopover } from './AttentionPopover';

interface TitleBarProps {
  section: AppSection;
  inRecognize: boolean;
  onSelectSection: (section: AppSection) => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  reviewCount: number;
  monitor: RecognitionMonitor;
  onJumpToRecognize: () => void;
  attention: AttentionItem[];
  onAttentionNavigate: (item: AttentionItem) => void;
  onAttentionAck: (ids: string[]) => void;
  canReturnPosition: boolean;
  onReturnPosition: () => void;
  showTocButton: boolean;
  onToggleToc: () => void;
  annotationSummaryOpen: boolean;
  onToggleAnnotationSummary: () => void;
  annotationsHidden: boolean;
  onToggleAnnotationsVisible: () => void;
  questionsOpen?: boolean;
  onToggleQuestions?: () => void;
  onOpenExport: () => void;
  prefs: UiPreferences;
  resolvedTheme: 'light' | 'dark';
  onUpdatePrefs: (patch: Partial<UiPreferences>) => void;
}

function RunningStatusPill({
  monitor,
  enabled,
  onJumpToRecognize,
}: {
  monitor: RecognitionMonitor;
  enabled: boolean;
  onJumpToRecognize: () => void;
}) {
  const { job, gpuUtil } = useRunningSummary(monitor, enabled);
  if (!enabled || !job) return null;
  const hasBlocks = job.total_blocks > 0;
  const progressPct = hasBlocks ? Math.min(100, Math.round((job.done_blocks / job.total_blocks) * 100)) : null;
  const label = progressPct !== null ? `${progressPct}%` : job.stage || '识别中';
  return (
    <button
      type="button"
      className="running-quiet"
      onClick={onJumpToRecognize}
      title={`正在识别：${job.course_title} · ${label}${typeof gpuUtil === 'number' ? ` · GPU ${gpuUtil}%` : ''}（点击查看）`}
      aria-label={`正在识别 ${job.course_title} ${label}`}
    >
      <span className="pulse-dot" />
      <span className="tabular">{label}</span>
    </button>
  );
}

function FontSizeMenu({
  scale,
  onSelect,
}: {
  scale: number;
  onSelect: (value: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('mousedown', onDocClick);
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('mousedown', onDocClick);
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div className="popover-anchor" ref={rootRef}>
      <button
        type="button"
        className={`icon-btn ${open ? 'active' : ''}`}
        onClick={() => setOpen((v) => !v)}
        title="阅读字号"
        aria-label="阅读字号"
        aria-expanded={open}
        style={{ fontSize: 12, fontWeight: 600, letterSpacing: '-0.03em', padding: '0 6px' }}
      >
        AA
      </button>
      {open && (
        <div className="popover-panel" style={{ width: 148, padding: 5 }}>
          <div className="popover-title" style={{ padding: '4px 8px 2px', margin: 0 }}>
            阅读字号
          </div>
          {SCALE_PRESETS.map((preset) => {
            const active = Math.abs(scale - preset.value) < 0.01;
            return (
              <button
                key={preset.value}
                type="button"
                className="context-menu-item"
                style={{ justifyContent: 'space-between', fontWeight: active ? 600 : 400 }}
                onClick={() => {
                  onSelect(preset.value);
                  setOpen(false);
                }}
              >
                <span>{preset.label}</span>
                {active && <Check size={13} style={{ color: 'var(--accent)' }} />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function TitleBar(props: TitleBarProps) {
  const {
    section,
    inRecognize,
    onSelectSection,
    sidebarOpen,
    onToggleSidebar,
    reviewCount,
    monitor,
    onJumpToRecognize,
    attention,
    onAttentionNavigate,
    onAttentionAck,
    canReturnPosition,
    onReturnPosition,
    showTocButton,
    onToggleToc,
    annotationSummaryOpen,
    onToggleAnnotationSummary,
    annotationsHidden,
    onToggleAnnotationsVisible,
    onOpenExport,
    questionsOpen,
    onToggleQuestions,
    prefs,
    resolvedTheme,
    onUpdatePrefs,
  } = props;

  return (
    <header className="titlebar" data-tauri-drag-region>
      <div className="titlebar-left" data-tauri-drag-region>
        <AttentionPopover
          items={attention}
          onNavigate={onAttentionNavigate}
          onAcknowledge={onAttentionAck}
        />

        {section === 'notes' && (
          <button
            type="button"
            className="icon-btn"
            onClick={onToggleSidebar}
            title={sidebarOpen ? '收起课程列表 (Ctrl+\\)' : '显示课程列表 (Ctrl+\\)'}
            aria-label={sidebarOpen ? '收起课程列表' : '显示课程列表'}
          >
            <PanelLeft size={15} />
          </button>
        )}
      </div>

      <div className="titlebar-center">
        <div className="segmented-control" role="tablist" aria-label="主导航">
          <button
            type="button"
            role="tab"
            aria-selected={section === 'notes'}
            className={`segmented-item ${section === 'notes' ? 'active' : ''}`}
            onClick={() => onSelectSection('notes')}
          >
            <span>{reviewCount > 0 ? `笔记 ${reviewCount}` : '笔记'}</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={section === 'workbench'}
            className={`segmented-item ${section === 'workbench' ? 'active' : ''}`}
            onClick={() => onSelectSection('workbench')}
          >
            <span>工作台</span>
          </button>
        </div>
      </div>

      <div className="titlebar-right" data-tauri-drag-region>
        <div className="titlebar-actions">
          <RunningStatusPill
            monitor={monitor}
            enabled={!inRecognize}
            onJumpToRecognize={onJumpToRecognize}
          />

          {section === 'notes' && (
            <>
              {canReturnPosition && (
                <button
                  type="button"
                  className="icon-btn"
                  onClick={onReturnPosition}
                  title="返回上次阅读位置"
                  aria-label="返回上次阅读位置"
                >
                  <Undo2 size={14} />
                </button>
              )}
              {onToggleQuestions && (
                <button
                  type="button"
                  className={`icon-btn ${questionsOpen ? 'active' : ''}`}
                  onClick={onToggleQuestions}
                  title="随读提问"
                  aria-label="随读提问"
                  aria-pressed={questionsOpen}
                >
                  <MessageCircleQuestion size={16} />
                </button>
              )}
              {showTocButton && !annotationSummaryOpen && (
                <button
                  type="button"
                  className="icon-btn"
                  onClick={onToggleToc}
                  title="目录"
                  aria-label="目录"
                >
                  <ListTree size={15} />
                </button>
              )}
              <button
                type="button"
                className={`icon-btn ${annotationSummaryOpen ? 'active' : ''}`}
                onClick={onToggleAnnotationSummary}
                title={annotationSummaryOpen ? '返回正文' : '标记汇总'}
                aria-label={annotationSummaryOpen ? '返回正文' : '标记汇总'}
              >
                {annotationSummaryOpen ? <FileText size={14} /> : <Highlighter size={14} />}
              </button>
              <button
                type="button"
                className="icon-btn"
                onClick={onOpenExport}
                title="导出笔记 (Ctrl+Shift+E)"
                aria-label="导出笔记"
              >
                <Share size={14} />
              </button>
              <FontSizeMenu
                scale={prefs.scale}
                onSelect={(value) => onUpdatePrefs({ scale: value })}
              />
            </>
          )}

          <AppearancePopover
            prefs={prefs}
            resolvedTheme={resolvedTheme}
            inNotes={section === 'notes'}
            annotationsHidden={annotationsHidden}
            onUpdatePrefs={onUpdatePrefs}
            onToggleAnnotationsVisible={onToggleAnnotationsVisible}
          />
        </div>

        <div className="titlebar-divider" />

        <div className="caption-controls" aria-label="窗口控制">
          <button
            type="button"
            className="caption-btn"
            title="最小化"
            aria-label="最小化"
            onClick={() => void native.minimize()}
          >
            <Minus size={14} />
          </button>
          <button
            type="button"
            className="caption-btn"
            title="最大化 / 还原"
            aria-label="最大化或还原"
            onClick={() => void native.toggleMaximize()}
          >
            <Square size={11} />
          </button>
          <button
            type="button"
            className="caption-btn close"
            title="关闭"
            aria-label="关闭"
            onClick={() => void native.close()}
          >
            <X size={15} />
          </button>
        </div>
      </div>
    </header>
  );
}
