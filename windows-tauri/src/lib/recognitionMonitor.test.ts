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
});
