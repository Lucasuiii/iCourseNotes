import { useCallback, useRef } from 'react';
import { createSerialQueue } from '../lib/asyncControl';
import { removeServiceFromAi, stripTransientAiKeys } from '../lib/aiContract';
import { errorMessage, rpc } from '../lib/ipc';
import type { AIServiceProfile, AISettings, AITaskKey, SettingsSnapshot, ToastMessage } from '../lib/types';

export interface UseAIProfilesParams {
  ai: AISettings | null;
  saveSettings: <T = unknown>(payload: Record<string, unknown>) => Promise<T>;
  onAiUpdated: (ai: AISettings) => void;
  onAgyUpdated: (patch: Partial<Pick<SettingsSnapshot, 'agy_enabled' | 'agy_model'>>) => void;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useAIProfiles({
  ai,
  saveSettings,
  onAiUpdated,
  onAgyUpdated,
  toast,
}: UseAIProfilesParams) {
  const aiStateRef = useRef<AISettings | null>(ai);
  const lastAiPropRef = useRef<AISettings | null>(ai);
  if (ai !== lastAiPropRef.current) {
    lastAiPropRef.current = ai;
    aiStateRef.current = ai;
  }
  const aiSaveQueueRef = useRef(createSerialQueue());

  const mutateAiProfiles = useCallback(
    async (updater: (current: AISettings) => AISettings): Promise<AISettings> => {
      return aiSaveQueueRef.current.enqueue(async () => {
        const current = aiStateRef.current;
        if (!current) {
          throw new Error('AI 配置尚未加载。');
        }
        const nextAi = updater(current);
        const saved = await saveSettings<{ ai?: AISettings }>({ ai_profiles: nextAi });
        const source = saved?.ai ?? (await rpc.call<SettingsSnapshot>('settings.get')).ai;
        const sanitized = stripTransientAiKeys(source);
        aiStateRef.current = sanitized;
        onAiUpdated(sanitized);
        return sanitized;
      });
    },
    [onAiUpdated, saveSettings]
  );

  const toggleAgy = useCallback(
    async (enabled: boolean) => {
      try {
        await saveSettings({ agy_enabled: enabled });
        onAgyUpdated({ agy_enabled: enabled });
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [onAgyUpdated, saveSettings, toast]
  );

  const changeAgyModel = useCallback(
    async (model: string) => {
      try {
        await saveSettings({ agy_model: model });
        onAgyUpdated({ agy_model: model });
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [onAgyUpdated, saveSettings, toast]
  );

  const saveService = useCallback(
    async (srv: AIServiceProfile) => {
      await mutateAiProfiles((current) => {
        const exists = current.services.some((s) => s.id === srv.id);
        const nextServices = exists
          ? current.services.map((s) => (s.id === srv.id ? srv : s))
          : [...current.services, srv];
        const nextPrimary = current.primary || srv.id;
        return { ...current, primary: nextPrimary, services: nextServices };
      });
      toast('已保存 AI 服务配置', 'success');
    },
    [mutateAiProfiles, toast]
  );

  const deleteService = useCallback(
    async (id: string) => {
      try {
        await mutateAiProfiles((current) => removeServiceFromAi(current, id));
        toast('已删除服务配置', 'info');
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [mutateAiProfiles, toast]
  );

  const setPrimaryService = useCallback(
    async (id: string) => {
      try {
        await mutateAiProfiles((current) => ({ ...current, primary: id }));
        toast('已切换默认 AI 服务', 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [mutateAiProfiles, toast]
  );

  const setTaskRoute = useCallback(
    async (task: AITaskKey, patch: { service?: string; model?: string }) => {
      try {
        await mutateAiProfiles((current) => {
          const nextTasks = { ...(current.tasks || {}) };
          const cleanService = patch.service?.trim() || '';
          const cleanModel = patch.model?.trim() || '';
          if (!cleanService && !cleanModel) {
            delete nextTasks[task];
          } else {
            nextTasks[task] = {
              ...(cleanService ? { service: cleanService } : {}),
              ...(cleanModel ? { model: cleanModel } : {}),
            };
          }
          return { ...current, tasks: nextTasks };
        });
      } catch (err) {
        toast(errorMessage(err), 'error');
        throw err;
      }
    },
    [mutateAiProfiles, toast]
  );

  return {
    toggleAgy,
    changeAgyModel,
    saveService,
    deleteService,
    setPrimaryService,
    setTaskRoute,
  };
}
