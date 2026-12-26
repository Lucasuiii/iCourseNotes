import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import type { AccountInfo, AISettings, SettingsSnapshot, ToastMessage } from '../lib/types';
import { useAIProfiles } from './useAIProfiles';

const DIAGNOSTIC_KEYS = [
  'gpu',
  'missing',
  'reader_missing',
  'campus_missing',
  'recognition_missing',
  'cuda_env',
  'ffmpeg_path',
  'local_cli_agents',
  'agy_available',
] as const satisfies readonly (keyof SettingsSnapshot)[];

function mergeDiagnosticSettings(prev: SettingsSnapshot, refreshed: SettingsSnapshot): SettingsSnapshot {
  const patch: Partial<SettingsSnapshot> = {};
  for (const key of DIAGNOSTIC_KEYS) {
    if (key in refreshed && refreshed[key] !== undefined) {
      (patch as Record<string, unknown>)[key] = refreshed[key];
    }
  }
  return { ...prev, ...patch };
}

export interface UseWorkspaceSettingsParams {
  invalidateReady: () => void;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useWorkspaceSettings({ invalidateReady, toast }: UseWorkspaceSettingsParams) {
  const [settings, setSettings] = useState<SettingsSnapshot | null>(null);
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);
  const settingsRef = useRef<SettingsSnapshot | null>(null);
  settingsRef.current = settings;
  const mountedRef = useRef(true);
  const doctorEpochRef = useRef(0);
  const pendingDoctorInFlightRef = useRef(false);
  const pendingDoctorEpochRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const bumpDoctorEpoch = useCallback(() => {
    doctorEpochRef.current += 1;
    pendingDoctorInFlightRef.current = false;
    return doctorEpochRef.current;
  }, []);

  const hydrateSettings = useCallback(
    (next: SettingsSnapshot | null) => {
      settingsRef.current = next;
      setSettings(next);

      if (next?.cuda_env?.state !== 'pending') {
        bumpDoctorEpoch();
        return;
      }

      if (pendingDoctorInFlightRef.current) {
        return;
      }

      const epoch = bumpDoctorEpoch();
      pendingDoctorInFlightRef.current = true;
      pendingDoctorEpochRef.current = epoch;

      void rpc
        .call<SettingsSnapshot>('env.doctor')
        .then((refreshed) => {
          if (!mountedRef.current || doctorEpochRef.current !== epoch) return;
          setSettings((prev) => (prev ? mergeDiagnosticSettings(prev, refreshed) : refreshed));
        })
        .catch((err) => {
          if (!mountedRef.current || doctorEpochRef.current !== epoch) return;
          setSettings((prev) => prev?.cuda_env?.state === 'pending'
            ? { ...prev, cuda_env: { ...prev.cuda_env, state: 'probe_failed', message: '环境检测失败，请点击「重新检查」。' } }
            : prev);
          toast(errorMessage(err), 'error');
        })
        .finally(() => {
          if (pendingDoctorEpochRef.current === epoch) {
            pendingDoctorInFlightRef.current = false;
          }
        });
    },
    [bumpDoctorEpoch, toast]
  );

  const hydrateAccounts = useCallback((next: AccountInfo[]) => {
    setAccounts(next);
  }, []);

  const mergeEnvSettings = useCallback(
    (refreshed: SettingsSnapshot) => {
      bumpDoctorEpoch();
      setSettings((prev) => (prev ? { ...prev, ...refreshed } : refreshed));
    },
    [bumpDoctorEpoch]
  );

  const saveSettings = useCallback(
    async <T = unknown>(payload: Record<string, unknown>): Promise<T> => {
      const res = await rpc.call<T>('settings.save', { payload });
      // Controller.save_settings clears scanned _found and RPC clears _last_ready.
      invalidateReady();
      return res;
    },
    [invalidateReady]
  );

  const handleAiUpdated = useCallback((sanitized: AISettings) => {
    setSettings((prev) => (prev ? { ...prev, ai: sanitized } : prev));
  }, []);

  const handleAgyUpdated = useCallback((patch: Partial<Pick<SettingsSnapshot, 'agy_enabled' | 'agy_model'>>) => {
    setSettings((prev) => (prev ? { ...prev, ...patch } : prev));
  }, []);

  const ai = useAIProfiles({
    ai: settings?.ai ?? null,
    saveSettings,
    onAiUpdated: handleAiUpdated,
    onAgyUpdated: handleAgyUpdated,
    toast,
  });

  const saveLocalSubscriptions = useCallback(
    async (mode: 'follow' | 'custom', ids: string, successText = '已保存本机课程订阅'): Promise<boolean> => {
      try {
        await saveSettings({ local_course_mode: mode, COURSE_IDS: ids });
        setSettings((prev) => (prev ? { ...prev, local_course_mode: mode, course_ids: ids } : prev));
        toast(successText, 'success');
        return true;
      } catch (err) {
        toast(errorMessage(err), 'error');
        return false;
      }
    },
    [saveSettings, toast]
  );

  const saveCloudSubscriptions = useCallback(
    async (ids: string, successText = '已同步云端 COURSE_IDS'): Promise<boolean> => {
      const current = settingsRef.current;
      if (!current) return false;
      try {
        await rpc.call('settings.update_cloud', { repo: current.repository, ids });
        setSettings((prev) => (prev ? { ...prev, cloud_courses: ids } : prev));
        toast(successText, 'success');
        return true;
      } catch (err) {
        toast(errorMessage(err), 'error');
        return false;
      }
    },
    [toast]
  );

  const saveAndReload = useCallback(
    async (payload: Record<string, unknown>, successText: string) => {
      try {
        await saveSettings(payload);
        const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
        bumpDoctorEpoch();
        setSettings(refreshed);
        toast(successText, 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [bumpDoctorEpoch, saveSettings, toast]
  );

  const importProject = useCallback(
    async (dir: string) => {
      try {
        await rpc.call('settings.import_project', { path: dir });
        invalidateReady();
        const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
        bumpDoctorEpoch();
        setSettings(refreshed);
        toast('已导入项目配置', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [bumpDoctorEpoch, invalidateReady, toast]
  );

  const createAccount = useCallback(
    async (name: string) => {
      try {
        const acc = await rpc.call<AccountInfo>('accounts.create', { name });
        setAccounts((prev) => [...prev, acc]);
        toast(`已创建本机账号「${acc.name}」`, 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [toast]
  );

  const completeEnrollment = useCallback(async () => {
    try {
      invalidateReady();
      const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
      bumpDoctorEpoch();
      setSettings(refreshed);
      toast('动态口令已绑定并加密保存', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [bumpDoctorEpoch, invalidateReady, toast]);

  const refreshDoctor = useCallback(async () => {
    const epoch = bumpDoctorEpoch();
    const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
    if (doctorEpochRef.current !== epoch) return;
    mergeEnvSettings(refreshed);
    toast('已完成本机环境检查', 'success');
  }, [bumpDoctorEpoch, mergeEnvSettings, toast]);

  const saveEnvPath = useCallback(
    async (key: string, path: string) => {
      await saveSettings({ [key]: path });
      const epoch = bumpDoctorEpoch();
      const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
      if (doctorEpochRef.current !== epoch) return;
      mergeEnvSettings(refreshed);
      toast(path ? '已更新模型路径' : '已恢复默认缓存路径', 'success');
    },
    [bumpDoctorEpoch, mergeEnvSettings, saveSettings, toast]
  );

  return {
    settings,
    accounts,
    hydrateSettings,
    hydrateAccounts,
    mergeEnvSettings,
    saveLocalSubscriptions,
    saveCloudSubscriptions,
    saveWorkspace: (payload: Record<string, unknown>) => saveAndReload(payload, '已加密保存工作区设置'),
    importProject,
    createAccount,
    saveCampus: (payload: Record<string, unknown>) => saveAndReload(payload, '已加密保存校园账号凭据'),
    completeEnrollment,
    refreshDoctor,
    saveEnvPath,
    ...ai,
  };
}
