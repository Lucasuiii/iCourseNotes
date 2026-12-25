import { afterEach, describe, expect, it, vi } from 'vitest';
import { native, rpc } from './ipc';

const mockInvoke = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => mockInvoke(...args),
}));

afterEach(() => {
  mockInvoke.mockReset();
  delete (window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
});

describe('rpc demo transport', () => {
  it('responds to ping and returns structured note list', async () => {
    rpc.mode = 'demo';
    const ping = await rpc.call<{ pong: boolean }>('rpc.ping');
    expect(ping.pong).toBe(true);

    const notes = await rpc.call<Array<{ id: string; title: string }>>('notes.list');
    expect(notes.length).toBeGreaterThanOrEqual(4);
    expect(notes[0].id).toBe('local-ds-08');
  });

  it('supports search and preference persistence', async () => {
    rpc.mode = 'demo';
    const res = await rpc.call<{ ids: string[] }>('notes.search', { query: '网络流' });
    expect(res.ids).toContain('local-ds-08');

    const saved = await rpc.call<{ accent: string; surface: string }>('ui.save_preferences', {
      accent: 'linear',
      surface: 'sage',
    });
    expect(saved.accent).toBe('linear');
    expect(saved.surface).toBe('sage');
  });

  it('throws on missing note id', async () => {
    rpc.mode = 'demo';
    await expect(rpc.call('notes.read', { note_id: 'does-not-exist' })).rejects.toThrow('未找到该笔记');
  });

  it('supports materials.add without fabricating fake frontend hashes', async () => {
    rpc.mode = 'demo';
    const res = await rpc.call<{ ok: boolean; added: boolean; references: Record<string, Array<{ name: string }>> }>(
      'materials.add',
      { course: '101', path: '/tmp/sample-handout.pdf' }
    );
    expect(res.ok).toBe(true);
    expect(res.added).toBe(true);
    expect(res.references['101'].some((f) => f.name === 'sample-handout.pdf')).toBe(true);
  });

  it('returns skipped ids from approve_many and per-item results from publish_many', async () => {
    rpc.mode = 'demo';
    const skipped = await rpc.call<string[]>('notes.approve_many', {
      versions: { 'local-ds-08': 'wrong-version', 'missing-id': 'v1' },
    });
    expect(skipped).toEqual(['local-ds-08', 'missing-id']);

    const pub = await rpc.call<{ results: Array<{ note_id: string; status: string }> }>('sync.publish_many', {
      requests: [{ note_id: 'remote-ds-07' }],
    });
    expect(pub.results[0]).toMatchObject({ note_id: 'remote-ds-07', status: 'failed' });
  });

  it('passes camelCase defaultName to Tauri save_file command', async () => {
    (window as { __TAURI_INTERNALS__?: { invoke: unknown } }).__TAURI_INTERNALS__ = { invoke: mockInvoke };
    mockInvoke.mockResolvedValue('/tmp/note.md');
    const saved = await native.saveFile({
      title: '导出 Markdown',
      default_name: 'note.md',
      extensions: ['md'],
    });
    expect(saved).toBe('/tmp/note.md');
    expect(mockInvoke).toHaveBeenCalledWith('save_file', {
      title: '导出 Markdown',
      defaultName: 'note.md',
      extensions: ['md'],
    });
  });
});
