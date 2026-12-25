import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RecognitionMonitor } from './recognitionMonitor';
import type { HardwareSample, QueueStatus } from './types';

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

function runningQueue(doneBlocks = 4, status: 'running' | 'awaiting_review' | 'paused' = 'running'): QueueStatus {
  return makeQueue({
    running: status === 'running',
    busy: status === 'running',
    paused: status === 'paused',
    active_job: status === 'running' ? 'job-1' : null,
    jobs: [
      {
        id: 'job-1',
        kind: 'campus',
        title: '第 01 讲',
        course_title: '数据结构',
        lecture_date: '2026-12-24',
        status,
        raw_status: status === 'awaiting_review' ? 'awaiting_content_review' : status,
        status_label: status === 'running' ? '正在本机识别' : status === 'paused' ? '已暂停' : '待审核',
        stage: '本机识别',
        stage_index: 3,
        stage_total: 7,
        done_blocks: doneBlocks,
        total_blocks: 20,
        elapsed_s: 120,
        eta_s: 240,
        model: 'Qwen3-ASR-1.7B · CUDA',
      },
    ],
  });
}

function makeSample(gpuUtil: number): HardwareSample {
  return {
    ts: Date.now() / 1000,
    gpu_util: gpuUtil,
    gpu_power_w: 120,
    vram_used_gb: 6,
    vram_total_gb: 12,
    ram_used_gb: 10,
    ram_total_gb: 32,
    cpu_util: 25,
    temp_c: 62,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('RecognitionMonitor', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('does not poll status or hardware when idle', async () => {
    const fetchStatus = vi.fn(async () => makeQueue());
    const fetchHardware = vi.fn(async () => makeSample(50));
    const settled = vi.fn();

    const monitor = new RecognitionMonitor({
      fetchStatus,
      fetchHardware,
      onQueueSettled: settled,
      activeIntervalMs: 1000,
      hardwareIntervalMs: 1000,
    });

    monitor.applyQueue(makeQueue(), { fromMutation: false });
    await vi.advanceTimersByTimeAsync(30_000);

    expect(fetchStatus).not.toHaveBeenCalled();
    expect(fetchHardware).not.toHaveBeenCalled();
    expect(settled).not.toHaveBeenCalled();
    monitor.dispose();
  });

  it('prevents overlapping status.get requests (non-reentrant)', async () => {
    const pending = deferred<QueueStatus>();
    const fetchStatus = vi.fn(() => pending.promise);
    const fetchHardware = vi.fn(async () => null);

    const monitor = new RecognitionMonitor({
      fetchStatus,
      fetchHardware,
      activeIntervalMs: 1000,
      hardwareIntervalMs: 5000,
    });

    monitor.applyQueue(runningQueue(1), { fromMutation: false });
    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchStatus).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetchStatus).toHaveBeenCalledTimes(1);

    pending.resolve(runningQueue(2));
    await Promise.resolve();
    await Promise.resolve();

    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchStatus).toHaveBeenCalledTimes(2);
    monitor.dispose();
  });

  it('discards stale in-flight status response after a newer mutation', async () => {
    const pending = deferred<QueueStatus>();
    const fetchStatus = vi.fn(() => pending.promise);
    const monitor = new RecognitionMonitor({
      fetchStatus,
      fetchHardware: vi.fn(async () => null),
      activeIntervalMs: 500,
    });

    monitor.applyQueue(runningQueue(1), { fromMutation: false });
    await vi.advanceTimersByTimeAsync(500);
    expect(fetchStatus).toHaveBeenCalledTimes(1);

    monitor.applyQueue(runningQueue(1, 'paused'), { fromMutation: true });
    pending.resolve(runningQueue(99, 'running'));
    await Promise.resolve();
    await Promise.resolve();

    expect(monitor.getQueue().paused).toBe(true);
    expect(monitor.getQueue().jobs[0].status).toBe('paused');
    expect(monitor.getQueue().jobs[0].done_blocks).toBe(1);
    monitor.dispose();
  });

  it('emits onQueueSettled when run finishes or pauses, never on initial seed', () => {
    const settled = vi.fn();
    const monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => makeQueue()),
      fetchHardware: vi.fn(async () => null),
      onQueueSettled: settled,
    });

    monitor.applyQueue(runningQueue(10, 'running'), { fromMutation: false });
    expect(settled).not.toHaveBeenCalled();

    monitor.applyQueue(runningQueue(10, 'paused'), { fromMutation: false });
    expect(settled).toHaveBeenCalledWith({
      finishedRun: true,
      pausedNow: true,
      notesChanged: false,
    });

    settled.mockClear();
    monitor.applyQueue(runningQueue(20, 'running'), { fromMutation: false });
    monitor.applyQueue(runningQueue(20, 'awaiting_review'), { fromMutation: false });
    expect(settled).toHaveBeenCalledWith({
      finishedRun: true,
      pausedNow: false,
      notesChanged: true,
    });
    monitor.dispose();
  });

  it('notifies only hardware subscribers on telemetry ticks', async () => {
    const queueListener = vi.fn();
    const hardwareListener = vi.fn();
    const monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => runningQueue(5)),
      fetchHardware: vi.fn(async () => makeSample(73)),
      activeIntervalMs: 60_000,
      hardwareIntervalMs: 1000,
    });

    monitor.subscribeQueue(queueListener);
    monitor.subscribeHardware(hardwareListener);

    monitor.applyQueue(runningQueue(5), { fromMutation: false });
    queueListener.mockClear();
    hardwareListener.mockClear();

    await vi.advanceTimersByTimeAsync(1000);
    expect(hardwareListener).toHaveBeenCalledTimes(1);
    expect(queueListener).not.toHaveBeenCalled();
    expect(monitor.getHardwareHistory()[0].gpu_util).toBe(73);
    monitor.dispose();
  });

  it('survives React StrictMode stop/start cycle with subscriptions and polling intact', async () => {
    const fetchStatus = vi.fn(async () => runningQueue(6));
    const queueListener = vi.fn();
    const monitor = new RecognitionMonitor({
      fetchStatus,
      fetchHardware: vi.fn(async () => null),
      activeIntervalMs: 1000,
    });

    monitor.subscribeQueue(queueListener);
    monitor.start();
    // Simulate StrictMode unmount cleanup followed by remount.
    monitor.stop();
    await vi.advanceTimersByTimeAsync(5000);
    expect(fetchStatus).not.toHaveBeenCalled();

    monitor.start();
    monitor.applyQueue(runningQueue(5), { fromMutation: false });
    expect(queueListener).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchStatus).toHaveBeenCalledTimes(1);
    expect(monitor.getQueue().jobs[0].done_blocks).toBe(6);
    monitor.dispose();
  });

  it('does not poll infinitely when persisted queue has queued jobs with running=false and paused=false', async () => {
    const fetchStatus = vi.fn(async () => makeQueue());
    const fetchHardware = vi.fn(async () => makeSample(40));
    const monitor = new RecognitionMonitor({
      fetchStatus,
      fetchHardware,
      activeIntervalMs: 1000,
      hardwareIntervalMs: 1000,
    });

    monitor.applyQueue(
      makeQueue({
        running: false,
        paused: false,
        jobs: [
          {
            id: 'q-1',
            kind: 'campus',
            title: '重启后排队课',
            course_title: '数据结构',
            lecture_date: '2026-12-24',
            status: 'queued',
            raw_status: 'queued',
            status_label: '排队中',
            stage: '等待识别',
            stage_index: 0,
            stage_total: 7,
            done_blocks: 0,
            total_blocks: 0,
            elapsed_s: null,
            eta_s: null,
            model: 'Qwen3-ASR-1.7B · CUDA',
          },
        ],
      }),
      { fromMutation: false }
    );

    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchStatus).not.toHaveBeenCalled();
    expect(fetchHardware).not.toHaveBeenCalled();
    monitor.dispose();
  });

  it('protects applyQueue with expectedEpoch against stale refreshCore and invalidateReady', () => {
    const monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => makeQueue()),
      fetchHardware: vi.fn(async () => null),
    });

    const staleEpoch = monitor.getEpoch();
    monitor.applyQueue(
      makeQueue({
        ready: [
          {
            id: 'r-1',
            course_id: '101',
            course_title: '数据结构',
            term: '2026–2027 秋季学期',
            title: '旧扫描',
            lecture_date: '2026-12-24',
          },
        ],
      }),
      { fromMutation: true }
    );

    // Older snapshot captured before mutation is discarded.
    monitor.applyQueue(runningQueue(9, 'running'), { fromMutation: false, expectedEpoch: staleEpoch });
    expect(monitor.getQueue().jobs).toHaveLength(0);
    expect(monitor.getQueue().ready).toHaveLength(1);

    // invalidateReady bumps epoch and clears ready list immediately.
    const beforeInvalidate = monitor.getEpoch();
    monitor.invalidateReady();
    expect(monitor.getQueue().ready).toHaveLength(0);
    expect(monitor.getEpoch()).toBe(beforeInvalidate + 1);

    // Stale pre-invalidate snapshot cannot resurrect ready rows.
    monitor.applyQueue(
      makeQueue({
        ready: [
          {
            id: 'r-stale',
            course_id: '101',
            course_title: '数据结构',
            term: '2026–2027 秋季学期',
            title: '已失效课次',
            lecture_date: '2026-12-24',
          },
        ],
      }),
      { fromMutation: false, expectedEpoch: beforeInvalidate }
    );
    expect(monitor.getQueue().ready).toHaveLength(0);
    monitor.dispose();
  });

  it('registers visibilitychange only between start() and stop(), avoiding StrictMode constructor leaks', () => {
    const addSpy = vi.spyOn(document, 'addEventListener');
    const removeSpy = vi.spyOn(document, 'removeEventListener');

    // Simulate React 19 StrictMode invoking useState initializer twice and discarding the first instance.
    const discarded = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => makeQueue()),
      fetchHardware: vi.fn(async () => null),
    });
    const active = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => makeQueue()),
      fetchHardware: vi.fn(async () => null),
    });
    expect(addSpy.mock.calls.filter(([t]) => t === 'visibilitychange')).toHaveLength(0);

    active.start();
    expect(addSpy.mock.calls.filter(([t]) => t === 'visibilitychange')).toHaveLength(1);
    active.stop();
    expect(removeSpy.mock.calls.filter(([t]) => t === 'visibilitychange')).toHaveLength(1);
    active.start();
    expect(addSpy.mock.calls.filter(([t]) => t === 'visibilitychange')).toHaveLength(2);
    active.stop();
    expect(removeSpy.mock.calls.filter(([t]) => t === 'visibilitychange')).toHaveLength(2);

    discarded.dispose();
    active.dispose();
    addSpy.mockRestore();
    removeSpy.mockRestore();
  });
});
