import { afterEach, describe, expect, it, vi } from 'vitest';
import { isReviewBlockedError, native, RPC_ERROR_CODES, rpc, RpcError } from './ipc';

const mockInvoke = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => mockInvoke(...args),
}));

afterEach(() => {
  mockInvoke.mockReset();
  vi.unstubAllGlobals();
  delete (window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
  rpc.setMode('demo');
});

describe('rpc demo transport', () => {
  it('responds to ping and returns structured note list', async () => {
    rpc.setMode('demo');
    const ping = await rpc.call<{ pong: boolean }>('rpc.ping');
    expect(ping.pong).toBe(true);

    const notes = await rpc.call<Array<{ id: string; title: string }>>('notes.list');
    expect(notes.length).toBeGreaterThanOrEqual(4);
    expect(notes[0].id).toBe('local-ds-08');
  });

  it('supports search and preference persistence', async () => {
    rpc.setMode('demo');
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
    rpc.setMode('demo');
    await expect(rpc.call('notes.read', { note_id: 'does-not-exist' })).rejects.toThrow('未找到该笔记');
  });

  it('supports materials.add without fabricating fake frontend hashes', async () => {
    rpc.setMode('demo');
    const res = await rpc.call<{ ok: boolean; added: boolean; references: Record<string, Array<{ name: string }>> }>(
      'materials.add',
      { course: '101', path: '/tmp/sample-handout.pdf' }
    );
    expect(res.ok).toBe(true);
    expect(res.added).toBe(true);
    expect(res.references['101'].some((f) => f.name === 'sample-handout.pdf')).toBe(true);
  });

  it('returns skipped ids from approve_many and per-item results from publish_many', async () => {
    rpc.setMode('demo');
    const skipped = await rpc.call<string[]>('notes.approve_many', {
      versions: { 'local-ds-08': 'wrong-version', 'missing-id': 'v1' },
    });
    expect(skipped).toEqual(['local-ds-08', 'missing-id']);

    const pub = await rpc.call<{ results: Array<{ note_id: string; status: string }> }>('sync.publish_many', {
      requests: [{ note_id: 'remote-ds-07' }],
    });
    expect(pub.results[0]).toMatchObject({ note_id: 'remote-ds-07', status: 'failed' });
  });

  it('preserves structured RpcError from Tauri rejections and detects REVIEW_BLOCKED by code', async () => {
    (window as { __TAURI_INTERNALS__?: { invoke: unknown } }).__TAURI_INTERNALS__ = { invoke: mockInvoke };
    rpc.setMode('tauri');
    mockInvoke.mockRejectedValueOnce({
      code: RPC_ERROR_CODES.REVIEW_BLOCKED,
      message: '请确认后再继续重试',
      data: { error_type: 'ClientError' },
    });
    try {
      await rpc.call('queue.resume');
      expect.fail('Expected RpcError');
    } catch (err) {
      expect(err).toBeInstanceOf(RpcError);
      expect(isReviewBlockedError(err)).toBe(true);
      expect((err as RpcError).code).toBe(-32010);
      expect(isReviewBlockedError({ code: -32001, message: 'legacy code' })).toBe(false);
      expect((err as RpcError).message).toBe('请确认后再继续重试');
      expect((err as RpcError).data).toEqual({ error_type: 'ClientError' });
    }
  });

  it('does not swallow dev-rpc TypeError into demo mode', async () => {
    rpc.setMode('dev-rpc');
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')));
    await expect(rpc.call('notes.list')).rejects.toBeInstanceOf(RpcError);
    expect(rpc.mode).toBe('dev-rpc');
  });

  it('preserves structured RpcError from dev-rpc JSON-RPC error packets', async () => {
    rpc.setMode('dev-rpc');
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce({
        status: 200,
        json: async () => ({
          error: { code: RPC_ERROR_CODES.INVALID_PARAMS, message: '参数错误', data: { error_type: 'ValueError' } },
        }),
      })
    );
    await expect(rpc.call('prompts.save')).rejects.toMatchObject({
      code: -32602,
      message: '参数错误',
      data: { error_type: 'ValueError' },
    });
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
