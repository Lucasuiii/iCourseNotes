import { useCallback, useRef, useState } from 'react';
import { errorMessage, rpc } from '../lib/ipc';
import type { AccountInfo, AISettings, SettingsSnapshot, ToastMessage } from '../lib/types';
import { useAIProfiles } from './useAIProfiles';

export interface UseWorkspaceSettingsParams {
  invalidateReady: () => void;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useWorkspaceSettings({ invalidateReady, toast }: UseWorkspaceSettingsParams) {
  const [settings, setSettings] = useState<SettingsSnapshot | null>(null);
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);
  const settingsRef = useRef<SettingsSnapshot | null>(null);
  settingsRef.current = settings;

  const hydrateSettings = useCallback((next: SettingsSnapshot | null) => {
    settingsRef.current = next;
    setSettings(next);
  }, []);

  const hydrateAccounts = useCallback((next: AccountInfo[]) => {
    setAccounts(next);
  }, []);

  const mergeEnvSettings = useCallback((refreshed: SettingsSnapshot) => {
    setSettings((prev) => (prev ? { ...prev, ...refreshed } : refreshed));
  }, []);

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
        setSettings(refreshed);
        toast(successText, 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [saveSettings, toast]
  );

  const importProject = useCallback(
    async (dir: string) => {
      try {
        await rpc.call('settings.import_project', { path: dir });
        invalidateReady();
        const refreshed = await rpc.call<SettingsSnapshot>('settings.get');
        setSettings(refreshed);
        toast('已导入项目配置', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [invalidateReady, toast]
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
      setSettings(refreshed);
      toast('动态口令已绑定并加密保存', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [invalidateReady, toast]);

  const refreshDoctor = useCallback(async () => {
    const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
    mergeEnvSettings(refreshed);
    toast('已完成本机环境检查', 'success');
  }, [mergeEnvSettings, toast]);

  const saveEnvPath = useCallback(
    async (key: string, path: string) => {
      await saveSettings({ [key]: path });
      const refreshed = await rpc.call<SettingsSnapshot>('env.doctor');
      mergeEnvSettings(refreshed);
      toast(path ? '已更新模型路径' : '已恢复默认缓存路径', 'success');
    },
    [mergeEnvSettings, saveSettings, toast]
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
