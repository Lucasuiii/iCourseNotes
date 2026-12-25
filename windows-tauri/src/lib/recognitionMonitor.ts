import { useCallback, useRef, useSyncExternalStore } from 'react';
import type { HardwareSample, JobStatus, QueueStatus, SyncState } from './types';

export const EMPTY_QUEUE: QueueStatus = {
  jobs: [],
  running: false,
  busy: false,
  paused: false,
  pausing: false,
  ready: [],
  sync_state: 'unknown',
  sync_local_sha: null,
  sync_remote_sha: null,
  sync_synced_at: null,
};

export interface SyncStatusSnapshot {
  sync_state: SyncState;
  sync_local_sha: string | null;
  sync_remote_sha: string | null;
  sync_synced_at: number | null;
}

export interface RunningSummarySnapshot {
  job: JobStatus | null;
  gpuUtil: number | undefined;
}

export interface QueueSettledEvent {
  finishedRun: boolean;
  pausedNow: boolean;
  notesChanged: boolean;
}

export interface RecognitionMonitorOptions {
  fetchStatus: () => Promise<QueueStatus>;
  fetchHardware: () => Promise<HardwareSample | null>;
  onQueueSettled?: (event: QueueSettledEvent) => void | Promise<void>;
  activeIntervalMs?: number;
  hiddenIntervalMs?: number;
  hardwareIntervalMs?: number;
}

const EMPTY_RUNNING_SUMMARY: RunningSummarySnapshot = { job: null, gpuUtil: undefined };
const EMPTY_HARDWARE: HardwareSample[] = [];

function isRunning(queue: QueueStatus): boolean {
  return Boolean(queue.running || queue.jobs.some((j) => j.status === 'running'));
}

function isQueueActive(queue: QueueStatus): boolean {
  return Boolean(isRunning(queue) || queue.pausing);
}

function settledSignature(queue: QueueStatus): string {
  return queue.jobs
    .filter(
      (j) =>
        j.status === 'awaiting_review' ||
        j.status === 'awaiting_publication' ||
        j.status === 'completed'
    )
    .map((j) => `${j.id}:${j.status}:${j.raw_status || ''}`)
    .sort()
    .join('|');
}

function resolveSyncState(queue: QueueStatus): SyncState {
  if (queue.sync_state === 'up_to_date' || queue.sync_state === 'outdated' || queue.sync_state === 'unknown') {
    return queue.sync_state;
  }
  if (queue.sync_local_sha && queue.sync_remote_sha) {
    return queue.sync_local_sha === queue.sync_remote_sha ? 'up_to_date' : 'outdated';
  }
  return 'unknown';
}

function isDocumentHidden(): boolean {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden';
}

/**
 * External store coordinating controlled, non-reentrant polling for recognition
 * queue status and GPU telemetry without triggering root App re-renders.
 */
export class RecognitionMonitor {
  private readonly fetchStatus: () => Promise<QueueStatus>;
  private readonly fetchHardware: () => Promise<HardwareSample | null>;
  private readonly onQueueSettled?: (event: QueueSettledEvent) => void | Promise<void>;
  private readonly activeIntervalMs: number;
  private readonly hiddenIntervalMs: number;
  private readonly hardwareIntervalMs: number;

  private queue: QueueStatus = EMPTY_QUEUE;
  private hardwareHistory: HardwareSample[] = EMPTY_HARDWARE;
  private activeHardwareJobId: string | null = null;

  private queueListeners = new Set<() => void>();
  private hardwareListeners = new Set<() => void>();

  private statusTimer: ReturnType<typeof setTimeout> | null = null;
  private hardwareTimer: ReturnType<typeof setTimeout> | null = null;
  private statusInFlight = false;
  private hardwareInFlight = false;
  private active = true;
  private disposed = false;
  private visibilityBound = false;
  private epoch = 0;

  private initialized = false;
  private wasRunning = false;
  private lastSettledSignature = '';

  private readonly handleVisibilityChange = () => {
    if (!this.active || this.disposed) return;
    if (!isDocumentHidden()) {
      if (isQueueActive(this.queue)) {
        this.clearStatusTimer();
        void this.refreshStatus();
      }
      if (isRunning(this.queue)) {
        this.clearHardwareTimer();
        void this.sampleHardware();
      }
    } else {
      this.clearHardwareTimer();
      this.reconcileStatusTimer();
    }
  };

  constructor(options: RecognitionMonitorOptions) {
    this.fetchStatus = options.fetchStatus;
    this.fetchHardware = options.fetchHardware;
    this.onQueueSettled = options.onQueueSettled;
    this.activeIntervalMs = options.activeIntervalMs ?? 1500;
    this.hiddenIntervalMs = options.hiddenIntervalMs ?? 5000;
    this.hardwareIntervalMs = options.hardwareIntervalMs ?? 2000;
  }

  private bindVisibility(): void {
    if (typeof document !== 'undefined' && !this.visibilityBound) {
      document.addEventListener('visibilitychange', this.handleVisibilityChange);
      this.visibilityBound = true;
    }
  }

  private unbindVisibility(): void {
    if (typeof document !== 'undefined' && this.visibilityBound) {
      document.removeEventListener('visibilitychange', this.handleVisibilityChange);
      this.visibilityBound = false;
    }
  }

  start(): void {
    this.active = true;
    this.disposed = false;
    this.bindVisibility();
    this.reconcileStatusTimer();
    this.reconcileHardwareTimer();
  }

  stop(): void {
    this.active = false;
    this.clearStatusTimer();
    this.clearHardwareTimer();
    this.unbindVisibility();
  }

  getQueue = (): QueueStatus => this.queue;

  getHardwareHistory = (): HardwareSample[] => this.hardwareHistory;

  getEpoch = (): number => this.epoch;

  invalidateReady(): void {
    if (this.disposed) return;
    this.epoch += 1;
    if (this.queue.ready.length === 0) return;
    this.queue = { ...this.queue, ready: [] };
    this.notifyQueue();
  }

  subscribeQueue = (listener: () => void): (() => void) => {
    this.queueListeners.add(listener);
    return () => {
      this.queueListeners.delete(listener);
    };
  };

  subscribeHardware = (listener: () => void): (() => void) => {
    this.hardwareListeners.add(listener);
    return () => {
      this.hardwareListeners.delete(listener);
    };
  };

  seedHardware(samples: HardwareSample[]): void {
    if (this.disposed || this.hardwareHistory.length > 0 || samples.length === 0) return;
    this.hardwareHistory = samples.slice(-120);
    this.notifyHardware();
  }

  /**
   * Apply a queue snapshot returned by a user mutation (enqueue/pause/resume)
   * or a confirmed status fetch. Bumps the epoch when `fromMutation` is true so
   * stale in-flight polls cannot overwrite newer user intent.
   */
  applyQueue(
    next: QueueStatus,
    { fromMutation = true, expectedEpoch }: { fromMutation?: boolean; expectedEpoch?: number } = {}
  ): void {
    if (this.disposed) return;
    if (expectedEpoch !== undefined && expectedEpoch !== this.epoch) return;
    if (fromMutation) {
      this.epoch += 1;
    }

    const nowRunning = isRunning(next);
    const nextSettled = settledSignature(next);
    const nextJobId =
      next.active_job ?? next.jobs.find((j) => j.status === 'running')?.id ?? null;

    const shouldNotifySettled =
      this.initialized &&
      ((this.wasRunning && !nowRunning) || nextSettled !== this.lastSettledSignature);
    const event: QueueSettledEvent | null = shouldNotifySettled
      ? {
          finishedRun: this.wasRunning && !nowRunning,
          pausedNow: Boolean(this.wasRunning && !nowRunning && next.paused),
          notesChanged: nextSettled !== this.lastSettledSignature,
        }
      : null;

    this.initialized = true;
    this.wasRunning = nowRunning;
    this.lastSettledSignature = nextSettled;

    if (nowRunning && nextJobId && nextJobId !== this.activeHardwareJobId) {
      this.activeHardwareJobId = nextJobId;
      if (this.hardwareHistory !== EMPTY_HARDWARE) {
        this.hardwareHistory = EMPTY_HARDWARE;
        this.notifyHardware();
      }
    } else if (!nowRunning) {
      this.activeHardwareJobId = null;
    }

    this.queue = next;
    this.notifyQueue();
    this.reconcileStatusTimer();
    this.reconcileHardwareTimer();

    if (event && this.onQueueSettled) {
      void Promise.resolve(this.onQueueSettled(event)).catch(() => {
        // Callers handle their own errors; never break polling state.
      });
    }
  }

  async refreshStatus(): Promise<QueueStatus | null> {
    if (this.disposed || this.statusInFlight) return null;
    this.statusInFlight = true;
    this.clearStatusTimer();
    const requestEpoch = this.epoch;
    try {
      const next = await this.fetchStatus();
      if (this.disposed || requestEpoch !== this.epoch) return null;
      if (next && Array.isArray(next.jobs)) {
        this.applyQueue(next, { fromMutation: false });
        return next;
      }
      return null;
    } catch {
      return null;
    } finally {
      this.statusInFlight = false;
      this.reconcileStatusTimer();
    }
  }

  async sampleHardware(): Promise<HardwareSample | null> {
    if (this.disposed || this.hardwareInFlight || !isRunning(this.queue) || isDocumentHidden()) {
      return null;
    }
    this.hardwareInFlight = true;
    this.clearHardwareTimer();
    const expectedJobId = this.activeHardwareJobId;
    try {
      const sample = await this.fetchHardware();
      if (this.disposed || !sample) return null;
      if (!isRunning(this.queue)) return null;
      if (expectedJobId && this.activeHardwareJobId && expectedJobId !== this.activeHardwareJobId) {
        return null;
      }
      this.hardwareHistory = [...this.hardwareHistory.slice(-119), sample];
      this.notifyHardware();
      return sample;
    } catch {
      return null;
    } finally {
      this.hardwareInFlight = false;
      this.reconcileHardwareTimer();
    }
  }

  dispose(): void {
    this.stop();
    this.disposed = true;
    this.queueListeners.clear();
    this.hardwareListeners.clear();
  }

  private notifyQueue(): void {
    this.queueListeners.forEach((fn) => fn());
  }

  private notifyHardware(): void {
    this.hardwareListeners.forEach((fn) => fn());
  }

  private clearStatusTimer(): void {
    if (this.statusTimer !== null) {
      clearTimeout(this.statusTimer);
      this.statusTimer = null;
    }
  }

  private clearHardwareTimer(): void {
    if (this.hardwareTimer !== null) {
      clearTimeout(this.hardwareTimer);
      this.hardwareTimer = null;
    }
  }

  private reconcileStatusTimer(): void {
    if (!this.active || this.disposed || this.statusInFlight || !isQueueActive(this.queue)) {
      if (!this.active || !isQueueActive(this.queue)) {
        this.clearStatusTimer();
      }
      return;
    }
    if (this.statusTimer !== null) return;
    const delay = isDocumentHidden() ? this.hiddenIntervalMs : this.activeIntervalMs;
    this.statusTimer = setTimeout(() => {
      this.statusTimer = null;
      void this.refreshStatus();
    }, delay);
  }

  private reconcileHardwareTimer(): void {
    if (!this.active || this.disposed || this.hardwareInFlight || !isRunning(this.queue) || isDocumentHidden()) {
      if (!this.active || !isRunning(this.queue) || isDocumentHidden()) {
        this.clearHardwareTimer();
      }
      return;
    }
    if (this.hardwareTimer !== null) return;
    this.hardwareTimer = setTimeout(() => {
      this.hardwareTimer = null;
      void this.sampleHardware();
    }, this.hardwareIntervalMs);
  }
}

export function useQueueSnapshot(monitor: RecognitionMonitor): QueueStatus {
  return useSyncExternalStore(monitor.subscribeQueue, monitor.getQueue, monitor.getQueue);
}

export function useHardwareHistory(monitor: RecognitionMonitor): HardwareSample[] {
  return useSyncExternalStore(
    monitor.subscribeHardware,
    monitor.getHardwareHistory,
    monitor.getHardwareHistory
  );
}

export function useReadyCount(monitor: RecognitionMonitor): number {
  const getCount = useCallback(() => monitor.getQueue().ready.length, [monitor]);
  return useSyncExternalStore(monitor.subscribeQueue, getCount, getCount);
}

export function useSyncStatus(monitor: RecognitionMonitor): SyncStatusSnapshot {
  const cacheRef = useRef<SyncStatusSnapshot | null>(null);
  const getSnapshot = useCallback((): SyncStatusSnapshot => {
    const q = monitor.getQueue();
    const next: SyncStatusSnapshot = {
      sync_state: resolveSyncState(q),
      sync_local_sha: q.sync_local_sha ?? null,
      sync_remote_sha: q.sync_remote_sha ?? null,
      sync_synced_at: q.sync_synced_at ?? null,
    };
    const prev = cacheRef.current;
    if (
      prev &&
      prev.sync_state === next.sync_state &&
      prev.sync_local_sha === next.sync_local_sha &&
      prev.sync_remote_sha === next.sync_remote_sha &&
      prev.sync_synced_at === next.sync_synced_at
    ) {
      return prev;
    }
    cacheRef.current = next;
    return next;
  }, [monitor]);
  return useSyncExternalStore(monitor.subscribeQueue, getSnapshot, getSnapshot);
}

export function useRunningSummary(
  monitor: RecognitionMonitor,
  enabled: boolean
): RunningSummarySnapshot {
  const cacheRef = useRef<RunningSummarySnapshot>(EMPTY_RUNNING_SUMMARY);
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      if (!enabled) return () => {};
      const unsubQ = monitor.subscribeQueue(onStoreChange);
      const unsubH = monitor.subscribeHardware(onStoreChange);
      return () => {
        unsubQ();
        unsubH();
      };
    },
    [monitor, enabled]
  );
  const getSnapshot = useCallback((): RunningSummarySnapshot => {
    if (!enabled) return EMPTY_RUNNING_SUMMARY;
    const q = monitor.getQueue();
    const job = q.jobs.find((j) => j.status === 'running') ?? null;
    if (!job) return EMPTY_RUNNING_SUMMARY;
    const history = monitor.getHardwareHistory();
    const gpuUtil = history.length > 0 ? history[history.length - 1].gpu_util : undefined;
    const prev = cacheRef.current;
    if (
      prev.job &&
      prev.job.id === job.id &&
      prev.job.course_title === job.course_title &&
      prev.job.stage === job.stage &&
      prev.job.done_blocks === job.done_blocks &&
      prev.job.total_blocks === job.total_blocks &&
      prev.gpuUtil === gpuUtil
    ) {
      return prev;
    }
    const next: RunningSummarySnapshot = { job, gpuUtil };
    cacheRef.current = next;
    return next;
  }, [monitor, enabled]);
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}
