import { describe, expect, it } from 'vitest';
import { ACCENT_PRESETS, applyThemeToDocument, courseTint, DEFAULT_PREFERENCES } from './theme';

describe('theme helpers', () => {
  it('exposes all 6 macOS accent presets', () => {
    expect(ACCENT_PRESETS.map((a) => a.key)).toEqual([
      'clay',
      'things',
      'linear',
      'perplexity',
      'bear',
      'graphite',
    ]);
  });

  it('applies light/dark surface and accent dataset attributes', () => {
    const mode = applyThemeToDocument({
      ...DEFAULT_PREFERENCES,
      appearance: 'dark',
      surface: 'paper',
      accent: 'things',
    });
    expect(mode).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(document.documentElement.dataset.surface).toBe('paper');
    expect(document.documentElement.dataset.accent).toBe('things');
  });

  it('computes deterministic course tint colors', () => {
    expect(courseTint('数据结构', false)).toBe(courseTint('数据结构', false));
    expect(courseTint('数据结构', true)).not.toBe(courseTint('数据结构', false));
  });
});
