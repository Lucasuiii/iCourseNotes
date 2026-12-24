import type { Accent, Appearance, Surface, UiPreferences } from './types';

export const ACCENT_PRESETS: Array<{ key: Accent; label: string; light: string; dark: string }> = [
  { key: 'clay', label: '赤陶', light: '#b5532a', dark: '#e8935f' },
  { key: 'things', label: '晴蓝', light: '#2f6cb0', dark: '#73aae8' },
  { key: 'linear', label: '极光靛', light: '#5e6ad2', dark: '#909bf5' },
  { key: 'perplexity', label: '青岚', light: '#1e7a78', dark: '#5ec4c0' },
  { key: 'bear', label: '绯红', light: '#b54446', dark: '#e48082' },
  { key: 'graphite', label: '石墨', light: '#44413c', dark: '#c8c2b6' },
];

export const SURFACE_PRESETS: Array<{ key: Surface; label: string }> = [
  { key: 'paper', label: '暖纸' },
  { key: 'clean', label: '素白' },
  { key: 'sage', label: '竹青' },
];

export const SCALE_PRESETS: Array<{ value: number; label: string }> = [
  { value: 0.92, label: '小' },
  { value: 1.0, label: '标准' },
  { value: 1.1, label: '大' },
  { value: 1.22, label: '特大' },
];

const COURSE_COLORS_LIGHT = ['#5b8cd8', '#52ab9d', '#d68c5c', '#9e7fd1', '#cc7384', '#8ca866'];
const COURSE_COLORS_DARK = ['#7ca8ea', '#6bc4b6', '#eba476', '#b79de3', '#e08e9e', '#a5c080'];

export function courseTint(name: string, dark: boolean): string {
  let hash = 0;
  for (let i = 0; i < name.length; i += 1) {
    hash = (hash * 31 + name.charCodeAt(i)) >>> 0;
  }
  const palette = dark ? COURSE_COLORS_DARK : COURSE_COLORS_LIGHT;
  return palette[hash % palette.length];
}

export function resolveTheme(appearance: Appearance): 'light' | 'dark' {
  if (appearance === 'light' || appearance === 'dark') return appearance;
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  return 'light';
}

export function applyThemeToDocument(prefs: UiPreferences): 'light' | 'dark' {
  const theme = resolveTheme(prefs.appearance);
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.dataset.surface = prefs.surface;
  root.dataset.accent = prefs.accent;
  root.dataset.material = prefs.material;
  return theme;
}

export const DEFAULT_PREFERENCES: UiPreferences = {
  appearance: 'system',
  surface: 'paper',
  accent: 'clay',
  scale: 1.0,
  export_annotations: true,
  material: 'mica',
  low_memory_asr: false,
};
