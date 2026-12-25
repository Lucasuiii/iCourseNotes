import type { AnnotationItem, HardwareSample } from './types';

export type TransportMode = 'tauri' | 'dev-rpc' | 'demo';

export const RPC_ERROR_CODES = {
  INVALID_PARAMS: -32602,
  APP_ERROR: -32000,
  REVIEW_BLOCKED: -32001,
} as const;

export class RpcError extends Error {
  readonly code: number;
  readonly data?: Record<string, unknown>;

  constructor(code: number, message: string, data?: Record<string, unknown>) {
    super(message);
    this.name = 'RpcError';
    this.code = code;
    this.data = data;
  }
}

export function toRpcError(err: unknown): RpcError {
  if (err instanceof RpcError) return err;
  if (err && typeof err === 'object') {
    const obj = err as { code?: unknown; message?: unknown; data?: unknown };
    if (typeof obj.message === 'string') {
      const code = typeof obj.code === 'number' ? obj.code : RPC_ERROR_CODES.APP_ERROR;
      const data = obj.data && typeof obj.data === 'object' ? (obj.data as Record<string, unknown>) : undefined;
      return new RpcError(code, obj.message, data);
    }
  }
  return new RpcError(RPC_ERROR_CODES.APP_ERROR, err instanceof Error ? err.message : String(err));
}

export function isReviewBlockedError(err: unknown): boolean {
  return err instanceof RpcError
    ? err.code === RPC_ERROR_CODES.REVIEW_BLOCKED
    : Boolean(
        err &&
          typeof err === 'object' &&
          'code' in err &&
          (err as { code?: unknown }).code === RPC_ERROR_CODES.REVIEW_BLOCKED
      );
}

export function errorMessage(err: unknown): string {
  if (err instanceof RpcError) return err.message;
  if (err instanceof Error) return err.message;
  if (err && typeof err === 'object' && 'message' in err && typeof (err as { message?: unknown }).message === 'string') {
    return (err as { message: string }).message;
  }
  return String(err);
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke?: (cmd: string, args?: Record<string, unknown>) => Promise<unknown>;
    };
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && Boolean(window.__TAURI_INTERNALS__?.invoke);
}

async function tauriInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  const mod = await import('@tauri-apps/api/core');
  return mod.invoke<T>(cmd, args);
}

export async function loadDemoHardwareHistory(): Promise<HardwareSample[]> {
  if (!import.meta.env.DEV) return [];
  const mod = await import('./demoTransport');
  return mod.getDemoHardwareHistory();
}

async function invokeDemo(method: string, params: Record<string, unknown>): Promise<unknown> {
  if (!import.meta.env.DEV) {
    throw new RpcError(RPC_ERROR_CODES.APP_ERROR, '当前环境未连接到桌面后端。');
  }
  const mod = await import('./demoTransport');
  return mod.demoDispatch(method, params);
}

class RpcClient {
  mode: TransportMode = import.meta.env.DEV ? 'demo' : 'tauri';
  private initialized = false;

  setMode(mode: TransportMode): void {
    this.mode = mode;
    this.initialized = true;
  }

  detectInitialMode(): TransportMode {
    if (this.initialized) return this.mode;
    this.initialized = true;
    if (typeof window !== 'undefined') {
      if (isTauriRuntime()) {
        this.mode = 'tauri';
        return this.mode;
      }
      if (import.meta.env.DEV) {
        const forceDemo = new URLSearchParams(window.location.search).get('demo') === '1';
        this.mode = forceDemo ? 'demo' : 'dev-rpc';
        return this.mode;
      }
    }
    this.mode = 'tauri';
    return this.mode;
  }

  async call<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    const mode = this.detectInitialMode();
    if (mode === 'tauri') {
      try {
        return await tauriInvoke<T>('rpc_call', { method, params });
      } catch (err) {
        throw toRpcError(err);
      }
    }
    if (mode === 'dev-rpc') {
      let res: Response;
      try {
        res = await fetch('/__rpc', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ method, params }),
        });
      } catch (err) {
        throw toRpcError(err);
      }
      if (res.status === 503 && import.meta.env.DEV) {
        this.mode = 'demo';
        return (await invokeDemo(method, params)) as T;
      }
      const packet = await res.json();
      if (packet.error) {
        throw toRpcError(packet.error);
      }
      return packet.result as T;
    }
    return (await invokeDemo(method, params)) as T;
  }
}

export const rpc = new RpcClient();

export const native = {
  minimize: () => (isTauriRuntime() ? tauriInvoke<void>('window_minimize') : Promise.resolve()),
  toggleMaximize: () => (isTauriRuntime() ? tauriInvoke<boolean>('window_toggle_maximize') : Promise.resolve(false)),
  close: () => (isTauriRuntime() ? tauriInvoke<void>('window_close') : Promise.resolve()),
  applyMaterial: (material: string, dark: boolean) =>
    isTauriRuntime() ? tauriInvoke<void>('apply_window_material', { material, dark }) : Promise.resolve(),
  openExternalUrl: async (url: string) => {
    if (isTauriRuntime()) {
      await tauriInvoke<void>('open_external_url', { url });
    } else {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  },
  pickFiles: async (opts: { title?: string; extensions?: string[]; multiple?: boolean }): Promise<string[]> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string[]>('pick_files', opts);
    }
    return [];
  },
  pickDirectory: async (title?: string): Promise<string | null> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string | null>('pick_directory', { title });
    }
    return null;
  },
  saveFile: async (opts: { title?: string; default_name?: string; extensions?: string[] }): Promise<string | null> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string | null>('save_file', {
        title: opts.title,
        defaultName: opts.default_name,
        extensions: opts.extensions,
      });
    }
    return opts.default_name || null;
  },
  openPath: async (path: string) => {
    if (isTauriRuntime()) {
      await tauriInvoke<void>('open_path', { path });
    }
  },
  switchWorkspace: async (workspace: string) => {
    if (isTauriRuntime()) {
      await tauriInvoke<void>('switch_workspace', { workspace });
    }
  },
  exportNotePdf: async (
    payload: Record<string, unknown>,
    options: Record<string, unknown>,
    outputPath: string
  ): Promise<string> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string>('export_note_pdf', { payload, options, outputPath });
    }
    throw new Error('原生 WebView2 PDF 导出仅在 Windows Tauri 桌面端可用。');
  },
  exportBatchPdf: async (
    jobs: Array<{
      payload: Record<string, unknown>;
      options: Record<string, unknown>;
      output_path: string;
      no_overwrite?: boolean;
    }>
  ): Promise<string[]> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string[]>('export_batch_pdf', { jobs });
    }
    throw new Error('原生 WebView2 批量 PDF 导出仅在 Windows Tauri 桌面端可用。');
  },
  exportMergedPdf: async (
    entries: Array<{ note: Record<string, unknown>; payload: Record<string, unknown>; options: Record<string, unknown> }>,
    outputPath: string
  ): Promise<string> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string>('export_merged_pdf', { entries, outputPath });
    }
    throw new Error('原生 WebView2 合并 PDF 导出仅在 Windows Tauri 桌面端可用。');
  },
  exportAnnotationSummaryPdf: async (
    items: AnnotationItem[],
    title: string,
    outputPath: string
  ): Promise<string> => {
    if (isTauriRuntime()) {
      return tauriInvoke<string>('export_annotation_summary_pdf', { items, title, outputPath });
    }
    throw new Error('原生 WebView2 标记汇总 PDF 导出仅在 Windows Tauri 桌面端可用。');
  },
};
