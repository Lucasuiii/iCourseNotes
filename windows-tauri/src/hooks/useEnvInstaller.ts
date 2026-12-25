import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import type { EnvInstallProgress, EnvTaskKey, SettingsSnapshot, ToastMessage } from '../lib/types';

const TASK_KEYS: readonly EnvTaskKey[] = ['cuda', 'ffmpeg', 'model'];

function defaultLabel(task: EnvTaskKey): string {
  if (task === 'cuda') return '正在准备 CUDA 依赖安装…';
  if (task === 'ffmpeg') return '正在准备 FFmpeg 组件…';
  return '正在连接模型仓库…';
}

function makeInitialProgress(task: EnvTaskKey): EnvInstallProgress {
  const now = Date.now() / 1000;
  return {
    task,
    active: true,
    stage: 'preparing',
    stage_label: defaultLabel(task),
    percent: 0,
    downloaded_bytes: null,
    total_bytes: null,
    detail: '',
    elapsed_s: 0,
    started_at: now,
    updated_at: now,
    error: null,
  };
}

export function useEnvInstaller({
  onRefreshSettings,
  toast,
}: {
  onRefreshSettings: (next: SettingsSnapshot) => void;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}) {
  const [activeTasks, setActiveTasks] = useState<Partial<Record<EnvTaskKey, boolean>>>({});
  const [progressByTask, setProgressByTask] = useState<Partial<Record<EnvTaskKey, EnvInstallProgress>>>({});
  const [taskErrors, setTaskErrors] = useState<Partial<Record<EnvTaskKey, string>>>({});
  const [elapsedByTask, setElapsedByTask] = useState<Partial<Record<EnvTaskKey, number>>>({});
  const startedAtRef = useRef<Partial<Record<EnvTaskKey, number>>>({});
  const pollInFlightRef = useRef(false);

  const anyActive = TASK_KEYS.some(
    (k) => Boolean(activeTasks[k]) || Boolean(progressByTask[k]?.active)
  );

  const applyProgressSnapshot = useCallback((snap: EnvInstallProgress | null | undefined) => {
    if (!snap) return;
    const map = snap.tasks || (snap.task ? { [snap.task]: snap } : {});
    setProgressByTask((prev) => {
      const next = { ...prev };
      for (const key of TASK_KEYS) {
        const incoming = map[key];
        if (!incoming) continue;
        next[key] = incoming;
        if (incoming.active && startedAtRef.current[key] == null) {
          startedAtRef.current[key] =
            typeof incoming.started_at === 'number' ? incoming.started_at * 1000 : Date.now();
        }
      }
      return next;
    });
    setTaskErrors((prev) => {
      const next = { ...prev };
      let changed = false;
      for (const key of TASK_KEYS) {
        const incoming = map[key];
        if (incoming && !incoming.active && incoming.stage === 'error' && incoming.error) {
          if (next[key] !== incoming.error) {
            next[key] = incoming.error;
            changed = true;
          }
        }
      }
      return changed ? next : prev;
    });
  }, []);

  // Pick up any already-active or recently failed task on initial app startup.
  useEffect(() => {
    let cancelled = false;
    void rpc
      .call<EnvInstallProgress>('env.progress')
      .then((snap) => {
        if (!cancelled) applyProgressSnapshot(snap);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [applyProgressSnapshot]);

  // Controlled non-reentrant polling lifted to App so tab switches never interrupt progress display.
  useEffect(() => {
    if (!anyActive) return;
    let cancelled = false;
    let timer: number | null = null;

    const tick = async () => {
      if (cancelled || pollInFlightRef.current) return;
      pollInFlightRef.current = true;
      try {
        const snap = await rpc.call<EnvInstallProgress>('env.progress');
        if (!cancelled) applyProgressSnapshot(snap);
      } catch {
        // Ignore transient poll errors while main RPC install continues.
      } finally {
        pollInFlightRef.current = false;
        if (!cancelled) {
          timer = window.setTimeout(() => void tick(), 800);
        }
      }
    };

    const clock = window.setInterval(() => {
      if (cancelled) return;
      const now = Date.now();
      setElapsedByTask(() => {
        const next: Partial<Record<EnvTaskKey, number>> = {};
        for (const key of TASK_KEYS) {
          const started = startedAtRef.current[key];
          if (started != null) {
            next[key] = Math.max(0, (now - started) / 1000);
          }
        }
        return next;
      });
    }, 1000);

    void tick();
    return () => {
      cancelled = true;
      if (timer !== null) window.clearTimeout(timer);
      window.clearInterval(clock);
    };
  }, [anyActive, applyProgressSnapshot]);

  const clearTaskError = useCallback((task: EnvTaskKey) => {
    setTaskErrors((prev) => {
      if (!prev[task]) return prev;
      const next = { ...prev };
      delete next[task];
      return next;
    });
  }, []);

  const runTask = useCallback(
    async (task: EnvTaskKey, work: () => Promise<void>, successMessage: string) => {
      if (activeTasks[task]) return;
      startedAtRef.current[task] = Date.now();
      setActiveTasks((prev) => ({ ...prev, [task]: true }));
      clearTaskError(task);
      setElapsedByTask((prev) => ({ ...prev, [task]: 0 }));
      setProgressByTask((prev) => ({ ...prev, [task]: makeInitialProgress(task) }));
      try {
        await work();
        const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
        onRefreshSettings(refreshed);
        toast(successMessage, 'success');
      } catch (err) {
        const msg = errorMessage(err);
        setTaskErrors((prev) => ({ ...prev, [task]: msg }));
        toast(msg, 'error');
      } finally {
        delete startedAtRef.current[task];
        setActiveTasks((prev) => ({ ...prev, [task]: false }));
        setElapsedByTask((prev) => {
          const next = { ...prev };
          delete next[task];
          return next;
        });
        setProgressByTask((prev) => {
          const next = { ...prev };
          delete next[task];
          return next;
        });
      }
    },
    [activeTasks, clearTaskError, onRefreshSettings, toast]
  );

  const installCuda = useCallback(
    (opts: { mirror: 'cn' | 'official'; repair: boolean }) => {
      toast(opts.repair ? '正在修复重装 CUDA 依赖…' : '正在安装 CUDA 版 PyTorch 与 Qwen3-ASR…', 'info');
      return runTask(
        'cuda',
        async () => {
          await rpc.call('env.install_cuda', opts);
        },
        'CUDA 依赖安装与校验已完成'
      );
    },
    [runTask, toast]
  );

  const installFfmpeg = useCallback(
    (mirror: 'cn' | 'official') => {
      toast('正在准备 FFmpeg…', 'info');
      return runTask(
        'ffmpeg',
        async () => {
          await rpc.call('env.install_ffmpeg', { mirror });
        },
        'FFmpeg 已就绪'
      );
    },
    [runTask, toast]
  );

  const prepareModel = useCallback(
    (mirror: 'cn' | 'official') => {
      toast('正在下载/校验 Qwen3-ASR-1.7B 权重…', 'info');
      return runTask(
        'model',
        async () => {
          await rpc.call('env.prepare_model', { mirror });
        },
        '模型权重已就绪'
      );
    },
    [runTask, toast]
  );

  return {
    activeTasks,
    progressByTask,
    taskErrors,
    elapsedByTask,
    installCuda,
    installFfmpeg,
    prepareModel,
    clearTaskError,
  };
}
