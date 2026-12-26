import { act } from 'react';
import { deferred, mountHook } from './hookTestUtils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { native, RPC_ERROR_CODES, rpc, RpcError } from '../lib/ipc';
import { RecognitionMonitor } from '../lib/recognitionMonitor';
import type { QueueStatus, ToastMessage } from '../lib/types';
import { useRecognitionActions, type UseRecognitionActionsParams } from './useRecognitionActions';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeQueue(overrides: Partial<QueueStatus> = {}): QueueStatus {
  return {
    jobs: [],
    running: false,
    busy: false,
    paused: false,
    pausing: false,
    ready: [],
    sync_state: 'unknown',
    sync_local_sha: null,
    sync_remote_sha: null,
    ...overrides,
  };
}

describe('useRecognitionActions', () => {
  let monitor: RecognitionMonitor;
  let toast: ReturnType<typeof createToastSpy>;
  const originalMode = rpc.mode;

  function createToastSpy() {
    return vi.fn((_text: string, _kind?: ToastMessage['kind']) => {});
  }

  beforeEach(() => {
    monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => makeQueue()),
      fetchHardware: vi.fn(async () => null),
    });
    toast = createToastSpy();
  });

  afterEach(() => {
    rpc.setMode(originalMode);
    monitor.dispose();
    vi.restoreAllMocks();
  });

  it('unifies default and course-scoped scans with queue epoch guard and concurrent scan guard', async () => {
    const scanGate = deferred<unknown>();
    const statusStarted = deferred<void>();
    const statusGate = deferred<QueueStatus>();
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string, params?: Record<string, unknown>) => {
      if (method === 'queue.scan' && params && 'course_ids' in params) {
        return { found: [] };
      }
      if (method === 'queue.scan') {
        return scanGate.promise;
      }
      if (method === 'status.get') {
        statusStarted.resolve();
        return statusGate.promise;
      }
      return {};
    }) as typeof rpc.call);

    const hook = mountHook<ReturnType<typeof useRecognitionActions>, UseRecognitionActionsParams>(
      useRecognitionActions,
      { monitor, toast }
    );

    let firstPromise!: Promise<boolean>;
    let duplicateResult = true;
    await act(async () => {
      firstPromise = hook.current.scanQueue();
      duplicateResult = await hook.current.scanQueue();
    });

    expect(duplicateResult).toBe(false);
    expect(hook.current.scanning).toBe(true);
    expect(callSpy).toHaveBeenCalledTimes(1);
    expect(callSpy).toHaveBeenCalledWith('queue.scan');

    await act(async () => {
      scanGate.resolve({ found: [] });
      await statusStarted.promise;
      // Settings save invalidates ready list while status.get is still in flight.
      monitor.invalidateReady();
      statusGate.resolve(
        makeQueue({
          ready: [
            {
              id: 'stale-1',
              course_id: '101',
              course_title: '数据结构',
              term: '2026-2027 秋季学期',
              title: '过期扫描结果',
              lecture_date: '2026-12-24',
            },
          ],
        })
      );
      const ok = await firstPromise;
      expect(ok).toBe(true);
    });

    // Epoch guard must discard the stale ready list captured before invalidateReady().
    expect(monitor.getQueue().ready).toHaveLength(0);
    expect(hook.current.scanning).toBe(false);
    expect(toast).toHaveBeenCalledWith('已检查最新课程回放', 'success');

    // Course-scoped scan uses the same command path with course_ids payload.
    callSpy.mockImplementation((async (method: string) => {
      if (method === 'status.get') {
        return makeQueue({
          ready: [
            {
              id: 'fresh-1',
              course_id: '101',
              course_title: '数据结构',
              term: '2026-2027 秋季学期',
              title: '新回放',
              lecture_date: '2026-12-25',
            },
          ],
        });
      }
      return { found: [] };
    }) as typeof rpc.call);

    await act(async () => {
      const ok = await hook.current.scanQueue(['101', '102']);
      expect(ok).toBe(true);
    });
    expect(callSpy).toHaveBeenCalledWith('queue.scan', { course_ids: ['101', '102'] });
    expect(monitor.getQueue().ready.map((r) => r.id)).toEqual(['fresh-1']);
    expect(toast).toHaveBeenCalledWith('已扫描 2 门选定课程', 'success');

    hook.unmount();
  });

  it('handles review-blocked resume errors and confirms retry with confirmed_review_ids', async () => {
    monitor.applyQueue(
      makeQueue({
        jobs: [
          {
            id: 'job-blocked',
            kind: 'campus',
            title: '第 01 讲',
            course_title: '数据结构',
            lecture_date: '2026-12-24',
            status: 'failed',
            stage: '理论审核',
            stage_index: 5,
            stage_total: 7,
            done_blocks: 20,
            total_blocks: 20,
            elapsed_s: 100,
            eta_s: null,
            model: 'Qwen3-ASR-1.7B',
            review_blocked: true,
          },
          {
            id: 'job-other-failed',
            kind: 'campus',
            title: '第 02 讲',
            course_title: '数据结构',
            lecture_date: '2026-12-25',
            status: 'failed',
            stage: '下载',
            stage_index: 0,
            stage_total: 7,
            done_blocks: 0,
            total_blocks: 0,
            elapsed_s: null,
            eta_s: null,
            model: 'Qwen3-ASR-1.7B',
            review_blocked: false,
          },
        ],
      }),
      { fromMutation: false }
    );

    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string, params?: Record<string, unknown>) => {
      if (method === 'queue.resume' && !params?.confirmed_review_ids) {
        throw new RpcError(RPC_ERROR_CODES.REVIEW_BLOCKED, '存在需人工确认的审核阻断任务');
      }
      if (method === 'queue.resume' && params?.confirmed_review_ids) {
        return makeQueue({ running: true, busy: true });
      }
      return makeQueue();
    }) as typeof rpc.call);

    const hook = mountHook<ReturnType<typeof useRecognitionActions>, UseRecognitionActionsParams>(
      useRecognitionActions,
      { monitor, toast }
    );

    await act(async () => {
      await hook.current.resumeQueue();
    });

    expect(hook.current.blockedReviewIds).toEqual(['job-blocked']);
    expect(toast).not.toHaveBeenCalled();

    await act(async () => {
      await hook.current.confirmBlockedReview();
    });

    expect(hook.current.blockedReviewIds).toBeNull();
    expect(callSpy).toHaveBeenLastCalledWith('queue.resume', {
      confirmed_review_ids: ['job-blocked'],
    });
    expect(monitor.getQueue().running).toBe(true);
    expect(toast).toHaveBeenCalledWith('已确认并继续队列', 'success');

    hook.unmount();
  });

  it('forwards enqueue, pause, importAudio RPC payloads and surfaces errors via toast', async () => {
    rpc.setMode('tauri');
    const pickSpy = vi.spyOn(native, 'pickFiles').mockResolvedValueOnce([]).mockResolvedValueOnce(['C:\\Audio\\lec08.mp3']);
    const callSpy = vi
      .spyOn(rpc, 'call')
      .mockResolvedValueOnce(makeQueue({ running: true }))
      .mockResolvedValueOnce(makeQueue({ paused: true }))
      .mockRejectedValueOnce(new Error('GPU 不可用'));

    const hook = mountHook<ReturnType<typeof useRecognitionActions>, UseRecognitionActionsParams>(
      useRecognitionActions,
      { monitor, toast }
    );

    // Empty file picker selection is a silent no-op.
    await act(async () => {
      await hook.current.importAudio();
    });
    expect(callSpy).not.toHaveBeenCalled();

    // Valid audio file selection enqueues with basename title.
    await act(async () => {
      await hook.current.importAudio();
    });
    expect(pickSpy).toHaveBeenCalledTimes(2);
    expect(callSpy).toHaveBeenCalledWith('queue.enqueue_file', {
      path: 'C:\\Audio\\lec08.mp3',
      title: 'lec08.mp3',
    });
    expect(toast).toHaveBeenCalledWith('已加入本地识别队列', 'success');

    await act(async () => {
      await hook.current.pauseQueue();
    });
    expect(callSpy).toHaveBeenCalledWith('queue.pause');
    expect(toast).toHaveBeenCalledWith('已请求在当前分块完成后暂停', 'info');

    await act(async () => {
      await hook.current.enqueueLectures(['lec-1', 'lec-2']);
    });
    expect(callSpy).toHaveBeenCalledWith('queue.enqueue', { lecture_ids: ['lec-1', 'lec-2'] });
    expect(toast).toHaveBeenCalledWith('GPU 不可用', 'error');

    hook.unmount();
  });
});
