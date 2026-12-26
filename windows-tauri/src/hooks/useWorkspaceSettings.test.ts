import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { rpc } from '../lib/ipc';
import type { AISettings, SettingsSnapshot, ToastMessage } from '../lib/types';
import { deferred, mountHook } from './hookTestUtils';
import { useWorkspaceSettings, type UseWorkspaceSettingsParams } from './useWorkspaceSettings';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function makeSettings(patch: Partial<SettingsSnapshot> = {}): SettingsSnapshot {
  return {
    configured: [],
    reader_missing: [],
    campus_missing: [],
    recognition_missing: [],
    gpu: null,
    missing: [],
    model_path: '',
    vad_path: '',
    course_ids: '101',
    cloud_courses: '101',
    local_course_mode: 'custom',
    doubao_enabled: false,
    agy_enabled: false,
    agy_available: true,
    agy_model: 'default',
    repository: 'owner/repo-a',
    suggested_project: null,
    ai: {
      primary: 's1',
      tasks: {},
      services: [
        { id: 's1', name: 'OpenAI', kind: 'openai', base: 'https://api.openai.com/v1', model: 'gpt-4o', has_key: true },
      ],
    },
    ...patch,
  };
}

function makeProps(overrides: Partial<UseWorkspaceSettingsParams> = {}): UseWorkspaceSettingsParams {
  return {
    invalidateReady: vi.fn(),
    toast: vi.fn((_text: string, _kind?: ToastMessage['kind']) => {}),
    ...overrides,
  };
}

describe('useWorkspaceSettings', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('invalidates ready on successful saves, skips on failure, and rethrows for workspace/campus', async () => {
    const props = makeProps();
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string, params?: Record<string, unknown>) => {
      if (method === 'settings.save') {
        const payload = params?.payload as Record<string, unknown> | undefined;
        if (payload?.fail) throw new Error('保存失败');
        return {};
      }
      if (method === 'settings.get') return makeSettings({ repository: 'owner/repo-b' });
      if (method === 'settings.import_project') return {};
      if (method === 'env.doctor') return makeSettings({ gpu: 'RTX 4090' });
      return {};
    }) as typeof rpc.call);

    const hook = mountHook(useWorkspaceSettings, props);
    act(() => {
      hook.current.hydrateSettings(makeSettings());
    });

    await act(async () => {
      await expect(hook.current.saveWorkspace({ fail: true })).rejects.toThrow('保存失败');
    });
    expect(props.invalidateReady).not.toHaveBeenCalled();
    expect(props.toast).toHaveBeenCalledWith('保存失败', 'error');

    await act(async () => {
      await hook.current.saveWorkspace({ repository: 'owner/repo-b' });
    });
    expect(props.invalidateReady).toHaveBeenCalledTimes(1);
    expect(hook.current.settings?.repository).toBe('owner/repo-b');
    expect(props.toast).toHaveBeenCalledWith('已加密保存工作区设置', 'success');

    await act(async () => {
      await expect(hook.current.saveCampus({ fail: true })).rejects.toThrow('保存失败');
    });
    expect(props.invalidateReady).toHaveBeenCalledTimes(1);

    await act(async () => {
      await hook.current.saveEnvPath('model_path', '/models/asr');
    });
    expect(callSpy).toHaveBeenCalledWith('settings.save', { payload: { model_path: '/models/asr' } });
    expect(callSpy).toHaveBeenCalledWith('env.doctor');
    expect(props.invalidateReady).toHaveBeenCalledTimes(2);
    expect(hook.current.settings?.gpu).toBe('RTX 4090');

    hook.unmount();
  });

  it('shares subscription save logic with current repository and preserves toast/failure semantics', async () => {
    const props = makeProps();
    let failCloud = false;
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation((async (method: string) => {
      if (method === 'settings.update_cloud' && failCloud) throw new Error('云端同步失败');
      return {};
    }) as typeof rpc.call);

    const hook = mountHook(useWorkspaceSettings, props);
    act(() => {
      hook.current.hydrateSettings(makeSettings({ repository: 'team/notes-repo' }));
    });

    let ok = false;
    await act(async () => {
      ok = await hook.current.saveLocalSubscriptions('custom', '101,102', '已更新本机订阅课程');
    });
    expect(ok).toBe(true);
    expect(props.invalidateReady).toHaveBeenCalledTimes(1);
    expect(hook.current.settings?.course_ids).toBe('101,102');
    expect(props.toast).toHaveBeenCalledWith('已更新本机订阅课程', 'success');

    await act(async () => {
      ok = await hook.current.saveCloudSubscriptions('201,202');
    });
    expect(ok).toBe(true);
    expect(callSpy).toHaveBeenCalledWith('settings.update_cloud', { repo: 'team/notes-repo', ids: '201,202' });
    expect(hook.current.settings?.cloud_courses).toBe('201,202');
    expect(props.toast).toHaveBeenCalledWith('已同步云端 COURSE_IDS', 'success');

    failCloud = true;
    await act(async () => {
      ok = await hook.current.saveCloudSubscriptions('999', '已更新云端订阅课程');
    });
    expect(ok).toBe(false);
    expect(hook.current.settings?.cloud_courses).toBe('201,202');
    expect(props.toast).toHaveBeenCalledWith('云端同步失败', 'error');

    hook.unmount();
  });

  it('serializes concurrent AI mutations in FIFO order, strips transient keys, and recovers after failure', async () => {
    const props = makeProps();
    const started = deferred<void>();
    const first = deferred<{ ai: AISettings }>();
    const savedPayloads: AISettings[] = [];
    let callIndex = 0;

    vi.spyOn(rpc, 'call').mockImplementation(((method: string, params?: Record<string, unknown>) => {
      if (method === 'settings.save') {
        const ai = (params?.payload as { ai_profiles: AISettings }).ai_profiles;
        savedPayloads.push(ai);
        callIndex += 1;
        if (callIndex === 1) {
          started.resolve();
          return first.promise;
        }
        if (callIndex === 2) return Promise.reject(new Error('第二次保存失败'));
        return Promise.resolve({
          ai: {
            ...ai,
            services: ai.services.map((s) => ({ ...s, key: 'sk-secret-must-strip' })),
          },
        });
      }
      return Promise.resolve({});
    }) as typeof rpc.call);

    const hook = mountHook(useWorkspaceSettings, props);
    act(() => {
      hook.current.hydrateSettings(makeSettings());
    });

    const p1 = hook.current.setTaskRoute('summary', { service: 's1', model: 'm1' });
    const p2 = hook.current.setTaskRoute('review', { service: 's1', model: 'm-fail' });
    const p3 = hook.current.saveService({
      id: 's2',
      name: 'DeepSeek',
      kind: 'deepseek',
      base: 'https://api.deepseek.com/v1',
      model: 'deepseek-chat',
      key: 'sk-transient',
    });

    // Only the first request should have been dispatched before it settles.
    await started.promise;
    expect(savedPayloads).toHaveLength(1);

    await act(async () => {
      first.resolve({
        ai: {
          primary: 's1',
          tasks: { summary: { service: 's1', model: 'm1' } },
          services: [
            {
              id: 's1',
              name: 'OpenAI',
              kind: 'openai',
              base: 'https://api.openai.com/v1',
              model: 'gpt-4o',
              key: 'sk-must-not-stay',
            },
          ],
        },
      });
      await p1;
      await expect(p2).rejects.toThrow('第二次保存失败');
      await p3;
    });

    expect(savedPayloads).toHaveLength(3);
    // p3 must see p1's summary route and NOT p2's failed review route.
    expect(savedPayloads[2].tasks.summary).toEqual({ service: 's1', model: 'm1' });
    expect(savedPayloads[2].tasks.review).toBeUndefined();
    expect(props.invalidateReady).toHaveBeenCalledTimes(2);
    expect(props.toast).toHaveBeenCalledWith('第二次保存失败', 'error');
    expect(props.toast).toHaveBeenCalledWith('已保存 AI 服务配置', 'success');

    // Transient keys must never remain in state, while has_key is preserved.
    const services = hook.current.settings?.ai.services ?? [];
    expect(services).toHaveLength(2);
    for (const srv of services) {
      expect('key' in srv).toBe(false);
      expect(srv.has_key).toBe(true);
    }

    hook.unmount();
  });

  it('auto-runs env.doctor once for pending cuda_env and merges only diagnostic fields', async () => {
    const props = makeProps();
    const doctor = deferred<SettingsSnapshot>();
    const pendingCuda = {
      state: 'pending' as const,
      deps_installed: false,
      cuda_build: false,
      gpu_available: false,
      site_dir: 'C:\\cuda-site',
      message: '检测中',
    };
    const readyCuda = {
      state: 'ready' as const,
      deps_installed: true,
      cuda_build: true,
      gpu_available: true,
      gpu_name: 'RTX 4090',
      site_dir: 'C:\\cuda-site',
      message: '已就绪',
    };

    const callSpy = vi.spyOn(rpc, 'call').mockImplementation(((method: string, params?: Record<string, unknown>) => {
      if (method === 'env.doctor') return doctor.promise;
      if (method === 'settings.save') {
        const ai = (params?.payload as { ai_profiles?: AISettings }).ai_profiles;
        return Promise.resolve(ai ? { ai } : {});
      }
      return Promise.resolve({});
    }) as typeof rpc.call);

    const hook = mountHook(useWorkspaceSettings, props);
    act(() => {
      hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda, gpu: null, repository: 'owner/initial' }));
      hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda, gpu: null, repository: 'owner/initial' }));
    });
    expect(callSpy).toHaveBeenCalledTimes(1);
    expect(callSpy).toHaveBeenCalledWith('env.doctor');

    // Newer AI and subscription edits made while background doctor is in flight.
    await act(async () => {
      await hook.current.setTaskRoute('summary', { service: 's1', model: 'gpt-4.1' });
      await hook.current.saveLocalSubscriptions('follow', '999');
    });

    await act(async () => {
      doctor.resolve(
        makeSettings({
          cuda_env: readyCuda,
          gpu: 'RTX 4090',
          missing: ['ffmpeg'],
          ffmpeg_path: '',
          repository: 'owner/stale-repo',
          course_ids: '101',
          local_course_mode: 'custom',
          model_path: '/stale/model',
          vad_path: '/stale/vad',
          ai: { primary: 'stale', tasks: {}, services: [] },
        })
      );
      await doctor.promise;
    });

    expect(hook.current.settings?.cuda_env).toEqual(readyCuda);
    expect(hook.current.settings?.gpu).toBe('RTX 4090');
    expect(hook.current.settings?.missing).toEqual(['ffmpeg']);
    // Non-diagnostic fields must NOT be overwritten by background env.doctor.
    expect(hook.current.settings?.repository).toBe('owner/initial');
    expect(hook.current.settings?.course_ids).toBe('999');
    expect(hook.current.settings?.local_course_mode).toBe('follow');
    expect(hook.current.settings?.model_path).toBe('');
    expect(hook.current.settings?.vad_path).toBe('');
    expect(hook.current.settings?.ai.primary).toBe('s1');
    expect(hook.current.settings?.ai.tasks.summary).toEqual({ service: 's1', model: 'gpt-4.1' });

    hook.unmount();
  });

  it('ignores late pending env.doctor responses after workspace save, manual refresh, install merge, path save, or non-pending hydrate', async () => {
    const pendingCuda = {
      state: 'pending' as const,
      deps_installed: false,
      cuda_build: false,
      gpu_available: false,
      site_dir: 'C:\\cuda-site',
      message: '检测中',
    };
    const staleDoctor = deferred<SettingsSnapshot>();
    const manualDoctor = deferred<SettingsSnapshot>();

    // Case 1: manual refresh supersedes pending background doctor.
    {
      const props = makeProps();
      let doctorCalls = 0;
      vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
        if (method === 'env.doctor') {
          doctorCalls += 1;
          return doctorCalls === 1 ? staleDoctor.promise : manualDoctor.promise;
        }
        return Promise.resolve({});
      }) as typeof rpc.call);

      const hook = mountHook(useWorkspaceSettings, props);
      act(() => {
        hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda, gpu: null }));
      });
      const refreshPromise = hook.current.refreshDoctor();
      await act(async () => {
        manualDoctor.resolve(makeSettings({ gpu: 'RTX 5090', cuda_env: { ...pendingCuda, state: 'ready', gpu_available: true } }));
        await refreshPromise;
        staleDoctor.resolve(makeSettings({ gpu: 'STALE GPU', cuda_env: { ...pendingCuda, state: 'not_installed' } }));
        await staleDoctor.promise;
      });
      expect(hook.current.settings?.gpu).toBe('RTX 5090');
      expect(hook.current.settings?.cuda_env?.state).toBe('ready');
      hook.unmount();
    }

    // Case 2: install completion (mergeEnvSettings) supersedes pending background doctor.
    {
      const late = deferred<SettingsSnapshot>();
      const props = makeProps();
      vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
        if (method === 'env.doctor') return late.promise;
        return Promise.resolve({});
      }) as typeof rpc.call);

      const hook = mountHook(useWorkspaceSettings, props);
      act(() => {
        hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda, gpu: null }));
        hook.current.mergeEnvSettings(makeSettings({ gpu: 'RTX 4080', cuda_env: { ...pendingCuda, state: 'ready', deps_installed: true, cuda_build: true, gpu_available: true } }));
      });
      await act(async () => {
        late.resolve(makeSettings({ gpu: 'OLD GPU', cuda_env: { ...pendingCuda, state: 'not_installed' } }));
        await late.promise;
      });
      expect(hook.current.settings?.gpu).toBe('RTX 4080');
      expect(hook.current.settings?.cuda_env?.state).toBe('ready');
      hook.unmount();
    }

    // Case 3: saveWorkspace supersedes pending background doctor.
    {
      const late = deferred<SettingsSnapshot>();
      const props = makeProps();
      vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
        if (method === 'env.doctor') return late.promise;
        if (method === 'settings.get') return Promise.resolve(makeSettings({ repository: 'owner/new-account', gpu: 'RTX 4070' }));
        return Promise.resolve({});
      }) as typeof rpc.call);

      const hook = mountHook(useWorkspaceSettings, props);
      act(() => {
        hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda, repository: 'owner/old' }));
      });
      await act(async () => {
        await hook.current.saveWorkspace({ repository: 'owner/new-account' });
        late.resolve(makeSettings({ repository: 'owner/stale', gpu: 'STALE' }));
        await late.promise;
      });
      expect(hook.current.settings?.repository).toBe('owner/new-account');
      expect(hook.current.settings?.gpu).toBe('RTX 4070');
      hook.unmount();
    }

    // Case 4: saveEnvPath supersedes pending background doctor.
    {
      const late = deferred<SettingsSnapshot>();
      const props = makeProps();
      let doctorCalls = 0;
      vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
        if (method === 'env.doctor') {
          doctorCalls += 1;
          return doctorCalls === 1 ? late.promise : Promise.resolve(makeSettings({ model_path: '/new/model', gpu: 'NEW PATH GPU' }));
        }
        return Promise.resolve({});
      }) as typeof rpc.call);

      const hook = mountHook(useWorkspaceSettings, props);
      act(() => {
        hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda }));
      });
      await act(async () => {
        await hook.current.saveEnvPath('model_path', '/new/model');
        late.resolve(makeSettings({ model_path: '/old/model', gpu: 'STALE' }));
        await late.promise;
      });
      expect(hook.current.settings?.model_path).toBe('/new/model');
      expect(hook.current.settings?.gpu).toBe('NEW PATH GPU');
      hook.unmount();
    }

    // Case 5: non-pending hydrateSettings does not invoke env.doctor and cancels prior pending call.
    {
      const late = deferred<SettingsSnapshot>();
      const props = makeProps();
      const callSpy = vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
        if (method === 'env.doctor') return late.promise;
        return Promise.resolve({});
      }) as typeof rpc.call);

      const hook = mountHook(useWorkspaceSettings, props);
      act(() => {
        hook.current.hydrateSettings(makeSettings({ cuda_env: pendingCuda }));
        hook.current.hydrateSettings(makeSettings({ cuda_env: { ...pendingCuda, state: 'ready', gpu_available: true }, gpu: 'HYDRATED' }));
      });
      expect(callSpy).toHaveBeenCalledTimes(1);
      await act(async () => {
        late.resolve(makeSettings({ gpu: 'STALE', cuda_env: { ...pendingCuda, state: 'not_installed' } }));
        await late.promise;
      });
      expect(hook.current.settings?.gpu).toBe('HYDRATED');
      expect(hook.current.settings?.cuda_env?.state).toBe('ready');
      hook.unmount();
    }
  });

  it('toasts error on failed pending env.doctor and allows manual retry', async () => {
    const props = makeProps();
    let attempt = 0;
    const readyCuda = {
      state: 'ready' as const,
      deps_installed: true,
      cuda_build: true,
      gpu_available: true,
      gpu_name: 'RTX 4090',
      site_dir: 'C:\\cuda-site',
      message: '已就绪',
    };
    const callSpy = vi.spyOn(rpc, 'call').mockImplementation(((method: string) => {
      if (method === 'env.doctor') {
        attempt += 1;
        if (attempt === 1) return Promise.reject(new Error('环境检查超时'));
        return Promise.resolve(makeSettings({ gpu: 'RTX 4090', cuda_env: readyCuda }));
      }
      return Promise.resolve({});
    }) as typeof rpc.call);

    const hook = mountHook(useWorkspaceSettings, props);
    await act(async () => {
      hook.current.hydrateSettings(
        makeSettings({
          cuda_env: {
            state: 'pending',
            deps_installed: false,
            cuda_build: false,
            gpu_available: false,
            site_dir: 'C:\\cuda-site',
            message: '检测中',
          },
        })
      );
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(props.toast).toHaveBeenCalledWith('环境检查超时', 'error');
    expect(hook.current.settings?.cuda_env?.state).toBe('probe_failed');

    await act(async () => {
      await hook.current.refreshDoctor();
    });

    expect(callSpy).toHaveBeenCalledTimes(2);
    expect(hook.current.settings?.cuda_env?.state).toBe('ready');
    expect(hook.current.settings?.gpu).toBe('RTX 4090');
    expect(props.toast).toHaveBeenCalledWith('已完成本机环境检查', 'success');

    hook.unmount();
  });
});
