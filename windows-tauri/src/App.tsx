import { useEffect, useState } from 'react';
import { TitleBar } from './components/TitleBar';
import { ToastStack } from './components/ToastStack';
import { rpc } from './lib/ipc';
import { applyThemeToDocument, DEFAULT_PREFERENCES } from './lib/theme';
import type { AppSection, ToastMessage, UiPreferences } from './lib/types';

export default function App() {
  const [section, setSection] = useState<AppSection>('notes');
  const [prefs, setPrefs] = useState<UiPreferences>(DEFAULT_PREFERENCES);
  const [resolvedTheme, setResolvedTheme] = useState<'light' | 'dark'>('light');
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [toasts] = useState<ToastMessage[]>([]);

  useEffect(() => {
    setResolvedTheme(applyThemeToDocument(prefs));
  }, [prefs]);

  return (
    <div className="app-shell">
      <TitleBar
        section={section}
        onSelectSection={setSection}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((v) => !v)}
        reviewCount={0}
        onJumpToRecognize={() => setSection('workbench')}
        attention={[]}
        onAttentionNavigate={() => {}}
        onAttentionAck={() => {}}
        canReturnPosition={false}
        onReturnPosition={() => {}}
        onToggleToc={() => {}}
        annotationSummaryOpen={false}
        onToggleAnnotationSummary={() => {}}
        annotationsHidden={false}
        onToggleAnnotationsVisible={() => {}}
        onOpenExport={() => {}}
        prefs={prefs}
        resolvedTheme={resolvedTheme}
        onUpdatePrefs={(patch) => setPrefs((p) => ({ ...p, ...patch }))}
        showDemoBadge={rpc.detectInitialMode() === 'demo'}
      />
      <main className="app-body" />
      <ToastStack toasts={toasts} />
    </div>
  );
}
