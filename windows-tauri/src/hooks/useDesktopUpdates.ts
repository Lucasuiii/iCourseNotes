import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { errorMessage, isTauriRuntime } from '../lib/ipc';
import type { ToastMessage } from '../lib/types';

export const OFFICIAL_RELEASES_URL = 'https://github.com/Lucasuiii/iCourseNotes/releases';
export const AUTO_CHECK_STORAGE_KEY = 'icoursenotes.desktopUpdate.autoCheck';
export const AUTO_DOWNLOAD_STORAGE_KEY = 'icoursenotes.desktopUpdate.autoDownload';

export interface UpdateInfo {
  version: string;
  size: number;
  verified: boolean;
  downloaded: boolean;
}

export type UpdateStatus =
  | 'idle'
  | 'checking'
  | 'up-to-date'
  | 'available'
  | 'downloading'
  | 'ready'
  | 'installing'
  | 'error';

export type UpdateAction = 'check' | 'download' | 'install';

type ToastFn = (text: string, kind?: ToastMessage['kind']) => void;

export interface DesktopUpdatesController {
  isSupported: boolean;
  status: UpdateStatus;
  updateInfo: UpdateInfo | null;
  error: string | null;
  failedAction: UpdateAction | null;
  autoCheck: boolean;
  autoDownload: boolean;
  setAutoCheck: (enabled: boolean) => void;
  setAutoDownload: (enabled: boolean) => void;
  checkForUpdates: (opts?: { quiet?: boolean }) => Promise<UpdateInfo | null>;
  downloadUpdate: (target?: UpdateInfo, opts?: { quiet?: boolean }) => Promise<UpdateInfo | null>;
  installUpdate: () => Promise<void>;
  retry: () => Promise<void>;
}

function readStoredBool(key: string): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(key) === 'true';
  } catch {
    return false;
  }
}

function writeStoredBool(key: string, value: boolean): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(key, value ? 'true' : 'false');
  } catch {
    // Ignore storage quota or restricted-context errors.
  }
}

async function callDesktopUpdate(action: UpdateAction, version: string): Promise<UpdateInfo | null> {
  return invoke<UpdateInfo | null>('desktop_update', { action, version });
}

export function useDesktopUpdates(toast: ToastFn): DesktopUpdatesController {
  const isSupported = isTauriRuntime();
  const [status, setStatus] = useState<UpdateStatus>('idle');
  const [updateInfo, setUpdateInfo] = useState<UpdateInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [failedAction, setFailedAction] = useState<UpdateAction | null>(null);
  const [autoCheck, setAutoCheckState] = useState<boolean>(() => readStoredBool(AUTO_CHECK_STORAGE_KEY));
  const [autoDownload, setAutoDownloadState] = useState<boolean>(() => readStoredBool(AUTO_DOWNLOAD_STORAGE_KEY));

  const toastRef = useRef<ToastFn>(toast);
  toastRef.current = toast;
  const autoCheckRef = useRef(autoCheck);
  autoCheckRef.current = autoCheck;
  const autoDownloadRef = useRef(autoDownload);
  autoDownloadRef.current = autoDownload;
  const updateInfoRef = useRef<UpdateInfo | null>(updateInfo);
  updateInfoRef.current = updateInfo;
  const failedActionRef = useRef<UpdateAction | null>(failedAction);
  failedActionRef.current = failedAction;

  const mountedRef = useRef(true);
  const inFlightRef = useRef(false);
  const startupCheckedRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const setAutoCheck = useCallback((enabled: boolean) => {
    autoCheckRef.current = enabled;
    setAutoCheckState(enabled);
    writeStoredBool(AUTO_CHECK_STORAGE_KEY, enabled);
  }, []);

  const setAutoDownload = useCallback((enabled: boolean) => {
    autoDownloadRef.current = enabled;
    setAutoDownloadState(enabled);
    writeStoredBool(AUTO_DOWNLOAD_STORAGE_KEY, enabled);
  }, []);

  const performDownload = useCallback(
    async (target: UpdateInfo, opts?: { quiet?: boolean }): Promise<UpdateInfo | null> => {
      if (!target.verified) return null;
      if (mountedRef.current) {
        setStatus('downloading');
        setError(null);
        setFailedAction(null);
      }
      try {
        const downloaded = await callDesktopUpdate('download', target.version);
        if (!downloaded?.verified || !downloaded.downloaded || downloaded.version !== target.version) {
          throw new Error('未收到已校验的安装包，请重新检查更新。');
        }
        const nextInfo = downloaded;
        updateInfoRef.current = nextInfo;
        if (mountedRef.current) {
          setUpdateInfo(nextInfo);
          setStatus(nextInfo.downloaded ? 'ready' : 'available');
        }
        toastRef.current(`新版本 v${nextInfo.version} 已下载，可确认后退出安装`, 'success');
        return nextInfo;
      } catch (err) {
        const msg = errorMessage(err);
        updateInfoRef.current = target;
        failedActionRef.current = 'download';
        if (mountedRef.current) {
          setUpdateInfo(target);
          setError(msg);
          setFailedAction('download');
          setStatus('error');
        }
        if (!opts?.quiet) {
          toastRef.current(`下载更新失败：${msg}`, 'error');
        } else {
          toastRef.current(`自动下载更新失败：${msg}`, 'error');
        }
        return null;
      }
    },
    []
  );

  const checkForUpdates = useCallback(
    async (opts?: { quiet?: boolean }): Promise<UpdateInfo | null> => {
      if (!isSupported || inFlightRef.current) return null;
      inFlightRef.current = true;
      if (mountedRef.current) {
        setStatus('checking');
        setError(null);
        setFailedAction(null);
      }
      try {
        const result = await callDesktopUpdate('check', '');
        if (!result) {
          updateInfoRef.current = null;
          failedActionRef.current = null;
          if (mountedRef.current) {
            setUpdateInfo(null);
            setStatus('up-to-date');
          }
          if (!opts?.quiet) {
            toastRef.current('当前已是最新版本', 'info');
          }
          return null;
        }

        updateInfoRef.current = result;
        failedActionRef.current = null;
        if (mountedRef.current) {
          setUpdateInfo(result);
        }

        if (!result.verified) {
          if (mountedRef.current) setStatus('available');
          toastRef.current(`发现新版本 v${result.version}（未签名），请前往官方发布页手动下载`, 'info');
          return result;
        }

        if (result.downloaded) {
          if (mountedRef.current) setStatus('ready');
          toastRef.current(`新版本 v${result.version} 已下载，可确认后退出安装`, 'info');
          return result;
        }

        if (mountedRef.current) setStatus('available');
        if (opts?.quiet && autoCheckRef.current && autoDownloadRef.current) {
          return await performDownload(result, opts);
        }
        toastRef.current(`发现新版本 v${result.version}`, 'info');
        return result;
      } catch (err) {
        const msg = errorMessage(err);
        failedActionRef.current = 'check';
        if (mountedRef.current) {
          setError(msg);
          setFailedAction('check');
          setStatus('error');
        }
        if (!opts?.quiet) {
          toastRef.current(`检查更新失败：${msg}`, 'error');
        }
        return null;
      } finally {
        inFlightRef.current = false;
      }
    },
    [isSupported, performDownload]
  );

  const downloadUpdate = useCallback(
    async (target?: UpdateInfo, opts?: { quiet?: boolean }): Promise<UpdateInfo | null> => {
      const candidate = target ?? updateInfoRef.current;
      if (!isSupported || inFlightRef.current || !candidate || !candidate.verified) return null;
      inFlightRef.current = true;
      try {
        return await performDownload(candidate, opts);
      } finally {
        inFlightRef.current = false;
      }
    },
    [isSupported, performDownload]
  );

  const installUpdate = useCallback(async (): Promise<void> => {
    const candidate = updateInfoRef.current;
    if (!isSupported || inFlightRef.current || !candidate || !candidate.verified || !candidate.downloaded) return;
    inFlightRef.current = true;
    if (mountedRef.current) {
      setStatus('installing');
      setError(null);
      setFailedAction(null);
    }
    try {
      // On success the desktop main process will exit to run the installer.
      await callDesktopUpdate('install', candidate.version);
    } catch (err) {
      const msg = errorMessage(err);
      failedActionRef.current = 'install';
      if (mountedRef.current) {
        setError(msg);
        setFailedAction('install');
        setStatus('error');
      }
      toastRef.current(`启动安装失败：${msg}`, 'error');
    } finally {
      inFlightRef.current = false;
    }
  }, [isSupported]);

  const retry = useCallback(async (): Promise<void> => {
    const action = failedActionRef.current;
    const candidate = updateInfoRef.current;
    if (action === 'download' && candidate?.verified) {
      await downloadUpdate(candidate);
      return;
    }
    await checkForUpdates();
  }, [checkForUpdates, downloadUpdate]);

  useEffect(() => {
    if (!isSupported || !autoCheckRef.current || startupCheckedRef.current) return;
    startupCheckedRef.current = true;
    void checkForUpdates({ quiet: true });
  }, [isSupported, checkForUpdates]);

  return {
    isSupported,
    status,
    updateInfo,
    error,
    failedAction,
    autoCheck,
    autoDownload,
    setAutoCheck,
    setAutoDownload,
    checkForUpdates,
    downloadUpdate,
    installUpdate,
    retry,
  };
}
