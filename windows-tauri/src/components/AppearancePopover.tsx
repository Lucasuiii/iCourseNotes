import { useEffect, useRef, useState } from 'react';
import { Monitor, Moon, Sun } from 'lucide-react';
import { ACCENT_PRESETS, SURFACE_PRESETS } from '../lib/theme';
import type { Appearance, UiPreferences } from '../lib/types';

interface AppearancePopoverProps {
  prefs: UiPreferences;
  resolvedTheme: 'light' | 'dark';
  inNotes: boolean;
  annotationsHidden: boolean;
  onUpdatePrefs: (patch: Partial<UiPreferences>) => void;
  onToggleAnnotationsVisible: () => void;
}

export function AppearancePopover({
  prefs,
  resolvedTheme,
  inNotes,
  annotationsHidden,
  onUpdatePrefs,
  onToggleAnnotationsVisible,
}: AppearancePopoverProps) {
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

  const modes: Array<{ key: Appearance; label: string; icon: typeof Monitor }> = [
    { key: 'system', label: '跟随系统', icon: Monitor },
    { key: 'light', label: '浅色', icon: Sun },
    { key: 'dark', label: '深色', icon: Moon },
  ];

  return (
    <div className="popover-anchor" ref={rootRef}>
      <button
        type="button"
        className="icon-btn"
        onClick={() => setOpen((v) => !v)}
        title="外观与阅读偏好"
        aria-label="外观与阅读偏好"
      >
        {resolvedTheme === 'dark' ? <Moon size={15} /> : <Sun size={15} />}
      </button>

      {open && (
        <div className="popover-panel">
          <div className="popover-title">外观模式</div>
          <div className="segmented-control" style={{ width: '100%', display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
            {modes.map((m) => {
              const Icon = m.icon;
              return (
                <button
                  key={m.key}
                  type="button"
                  className={`segmented-item ${prefs.appearance === m.key ? 'active' : ''}`}
                  style={{ padding: '4px 6px', justifyContent: 'center', fontSize: 11.5 }}
                  onClick={() => onUpdatePrefs({ appearance: m.key })}
                >
                  <Icon size={12} />
                  {m.label}
                </button>
              );
            })}
          </div>

          <div className="popover-title" style={{ marginTop: 14 }}>纸张底色</div>
          <div className="segmented-control" style={{ width: '100%', display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)' }}>
            {SURFACE_PRESETS.map((s) => (
              <button
                key={s.key}
                type="button"
                className={`segmented-item ${prefs.surface === s.key ? 'active' : ''}`}
                style={{ padding: '4px 6px', justifyContent: 'center', fontSize: 11.5 }}
                onClick={() => onUpdatePrefs({ surface: s.key })}
              >
                {s.label}
              </button>
            ))}
          </div>

          <div className="popover-title" style={{ marginTop: 14 }}>主题强调色</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6 }}>
            {ACCENT_PRESETS.map((preset) => {
              const active = prefs.accent === preset.key;
              const swatch = resolvedTheme === 'dark' ? preset.dark : preset.light;
              return (
                <button
                  key={preset.key}
                  type="button"
                  className={`btn btn-sm ${active ? 'active' : ''}`}
                  style={{
                    justifyContent: 'flex-start',
                    padding: '0 8px',
                    borderColor: active ? swatch : 'var(--border)',
                    background: active ? 'var(--accent-soft)' : 'var(--bg-elevated)',
                  }}
                  onClick={() => onUpdatePrefs({ accent: preset.key })}
                >
                  <span style={{ width: 10, height: 10, borderRadius: '50%', background: swatch, flexShrink: 0 }} />
                  <span>{preset.label}</span>
                </button>
              );
            })}
          </div>

          {inNotes && (
            <>
              <div className="context-menu-sep" style={{ margin: '12px 0 8px' }} />
              <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer', padding: '4px 2px' }}>
                <span>暂时隐藏个人批注 (M)</span>
                <input
                  type="checkbox"
                  className="switch"
                  checked={annotationsHidden}
                  onChange={onToggleAnnotationsVisible}
                />
              </label>
            </>
          )}
        </div>
      )}
    </div>
  );
}
