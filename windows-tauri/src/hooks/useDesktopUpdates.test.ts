import { act, createElement, StrictMode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { UiPreferences } from '../lib/types';

const invokeMock = vi.fn();
const openExternalUrlMock = vi.fn();
let tauriRuntime = false;

vi.mock('@tauri-apps/api/core', () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

vi.mock('../lib/ipc', () => ({
  isTauriRuntime: () => tauriRuntime,
  errorMessage: (err: unknown) => (err instanceof Error ? err.message : String(err)),
  native: {
    openExternalUrl: (...args: unknown[]) => openExternalUrlMock(...args),
  },
}));

import {
  AUTO_CHECK_STORAGE_KEY,
  AUTO_DOWNLOAD_STORAGE_KEY,
  OFFICIAL_RELEASES_URL,
  type UpdateInfo,
  useDesktopUpdates,
} from './useDesktopUpdates';
import { AboutFeaturesView } from '../views/AboutFeaturesView';
import { mountHook } from './hookTestUtils';

const BASE_PREFS: UiPreferences = {
  appearance: 'system',
  surface: 'paper',
  accent: 'clay',
  scale: 1,
  export_annotations: true,
  material: 'mica',
  low_memory_asr: false,
};

beforeEach(() => {
  (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  tauriRuntime = false;
  invokeMock.mockReset();
  openExternalUrlMock.mockReset();
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
});

describe('useDesktopUpdates', () => {
  it('defaults autoCheck and autoDownload to false and skips invoke outside Tauri', async () => {
    const toast = vi.fn();
    const hook = mountHook(useDesktopUpdates, toast);

    expect(hook.current.isSupported).toBe(false);
    expect(hook.current.autoCheck).toBe(false);
    expect(hook.current.autoDownload).toBe(false);

    await act(async () => {
      await hook.current.checkForUpdates();
    });
    expect(invokeMock).not.toHaveBeenCalled();

    act(() => {
      hook.current.setAutoCheck(true);
      hook.current.setAutoDownload(true);
    });
    expect(window.localStorage.getItem(AUTO_CHECK_STORAGE_KEY)).toBe('true');
    expect(window.localStorage.getItem(AUTO_DOWNLOAD_STORAGE_KEY)).toBe('true');

    hook.unmount();
  });

  it('deduplicates quiet startup check under React StrictMode and auto-downloads only verified updates', async () => {
    tauriRuntime = true;
    window.localStorage.setItem(AUTO_CHECK_STORAGE_KEY, 'true');
    window.localStorage.setItem(AUTO_DOWNLOAD_STORAGE_KEY, 'true');

    const available: UpdateInfo = { version: '2.1.0', size: 1024 * 1024, verified: true, downloaded: false };
    const downloaded: UpdateInfo = { ...available, downloaded: true };
    invokeMock.mockResolvedValueOnce(available).mockResolvedValueOnce(downloaded);

    const toast = vi.fn();
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root: Root = createRoot(container);
    let latest!: ReturnType<typeof useDesktopUpdates>;

    function Harness() {
      latest = useDesktopUpdates(toast);
      return null;
    }

    await act(async () => {
      root.render(createElement(StrictMode, null, createElement(Harness)));
    });

    expect(invokeMock).toHaveBeenCalledTimes(2);
    expect(invokeMock).toHaveBeenNthCalledWith(1, 'desktop_update', { action: 'check', version: '' });
    expect(invokeMock).toHaveBeenNthCalledWith(2, 'desktop_update', { action: 'download', version: '2.1.0' });
    expect(latest.status).toBe('ready');
    expect(latest.updateInfo).toEqual(downloaded);
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('2.1.0'), 'success');

    act(() => {
      root.unmount();
    });
    container.remove();
  });

  it('does not auto-download unverified updates and blocks direct download/install calls', async () => {
    tauriRuntime = true;
    window.localStorage.setItem(AUTO_CHECK_STORAGE_KEY, 'true');
    window.localStorage.setItem(AUTO_DOWNLOAD_STORAGE_KEY, 'true');

    const unverified: UpdateInfo = { version: '2.2.0', size: 2048, verified: false, downloaded: false };
    invokeMock.mockResolvedValueOnce(unverified);

    const toast = vi.fn();
    const hook = mountHook(useDesktopUpdates, toast);

    await act(async () => {
      await Promise.resolve();
    });

    expect(invokeMock).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith('desktop_update', { action: 'check', version: '' });
    expect(hook.current.status).toBe('available');
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('未签名'), 'info');

    await act(async () => {
      await hook.current.downloadUpdate(unverified);
      await hook.current.installUpdate();
    });
    expect(invokeMock).toHaveBeenCalledTimes(1);

    hook.unmount();
  });

  it('handles check failure and retries cleanly', async () => {
    tauriRuntime = true;
    invokeMock.mockRejectedValueOnce(new Error('network error')).mockResolvedValueOnce(null);

    const toast = vi.fn();
    const hook = mountHook(useDesktopUpdates, toast);

    await act(async () => {
      await hook.current.checkForUpdates();
    });
    expect(hook.current.status).toBe('error');
    expect(hook.current.failedAction).toBe('check');
    expect(hook.current.error).toContain('network error');

    await act(async () => {
      await hook.current.retry();
    });
    expect(hook.current.status).toBe('up-to-date');
    expect(hook.current.error).toBeNull();
    expect(toast).toHaveBeenCalledWith('当前已是最新版本', 'info');

    hook.unmount();
  });
});

describe('AboutFeaturesView', () => {
  it('always uses the fixed official releases URL instead of the repository prop', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root: Root = createRoot(container);

    act(() => {
      root.render(
        createElement(AboutFeaturesView, {
          prefs: BASE_PREFS,
          repository: 'attacker/evil-repo',
          onUpdatePrefs: () => {},
        })
      );
    });

    const button = container.querySelector<HTMLButtonElement>('button.btn');
    act(() => {
      button?.click();
    });
    expect(openExternalUrlMock).toHaveBeenCalledWith(OFFICIAL_RELEASES_URL);
    expect(openExternalUrlMock).not.toHaveBeenCalledWith(expect.stringContaining('evil-repo'));

    act(() => {
      root.unmount();
    });
    container.remove();
  });

  it('requires explicit confirmation via ModalShell before calling installUpdate', () => {
    const installUpdate = vi.fn().mockResolvedValue(undefined);
    const updates = {
      isSupported: true,
      status: 'ready' as const,
      updateInfo: { version: '2.1.0', size: 1024, verified: true, downloaded: true },
      error: null,
      failedAction: null,
      autoCheck: false,
      autoDownload: false,
      setAutoCheck: vi.fn(),
      setAutoDownload: vi.fn(),
      checkForUpdates: vi.fn(),
      downloadUpdate: vi.fn(),
      installUpdate,
      retry: vi.fn(),
    };

    const container = document.createElement('div');
    document.body.appendChild(container);
    const root: Root = createRoot(container);

    act(() => {
      root.render(
        createElement(AboutFeaturesView, {
          prefs: BASE_PREFS,
          repository: 'Lucasuiii/iCourseNotes',
          onUpdatePrefs: () => {},
          updates,
        })
      );
    });

    const installBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('退出并安装')
    );
    expect(installBtn).toBeDefined();

    act(() => {
      installBtn?.click();
    });
    expect(installUpdate).not.toHaveBeenCalled();
    expect(container.textContent).toContain('保存所有未保存的设置');

    const confirmBtn = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('确认退出并安装')
    );
    act(() => {
      confirmBtn?.click();
    });
    expect(installUpdate).toHaveBeenCalledTimes(1);

    act(() => {
      root.unmount();
    });
    container.remove();
  });
});
