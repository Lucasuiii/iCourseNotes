import type { AIServiceKind, AIServiceProfile, AISettings, AITaskKey } from './types';

export const DEEPSEEK_BASE_URL = 'https://api.deepseek.com/v1';
export const DEFAULT_MAX_TOKENS = 16384;
export const MIN_MAX_TOKENS = 256;
export const MAX_MAX_TOKENS = 131072;

export const LOCAL_AI_KINDS: readonly AIServiceKind[] = ['antigravity', 'claude', 'codex'];

export const SERVICE_KIND_OPTIONS: ReadonlyArray<{ value: AIServiceKind; label: string }> = [
  { value: 'openai', label: 'OpenAI 兼容' },
  { value: 'anthropic', label: 'Anthropic 兼容' },
  { value: 'deepseek', label: 'DeepSeek 官方' },
  { value: 'antigravity', label: 'Antigravity' },
  { value: 'claude', label: 'Claude Code' },
  { value: 'codex', label: 'Codex' },
];

/** Exact reasoning effort options mirrored from windows_app/ai_ui.py & src/ai/cli_provider.py. */
export const EFFORT_OPTIONS_BY_KIND: Readonly<Record<AIServiceKind, readonly string[]>> = {
  openai: [],
  anthropic: [],
  antigravity: [],
  deepseek: ['off', 'low', 'high', 'max'],
  claude: ['low', 'medium', 'high', 'xhigh', 'max'],
  codex: ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
};

export const KNOWN_DEFAULT_BASES: readonly string[] = [
  'https://api.openai.com/v1',
  'https://api.anthropic.com',
  DEEPSEEK_BASE_URL,
];

export function isLocalAiKind(kind: AIServiceKind): boolean {
  return LOCAL_AI_KINDS.includes(kind);
}

export function defaultBaseForKind(kind: AIServiceKind): string {
  if (kind === 'deepseek') return DEEPSEEK_BASE_URL;
  if (kind === 'openai') return 'https://api.openai.com/v1';
  if (kind === 'anthropic') return 'https://api.anthropic.com';
  return '';
}

export function nextBaseForKindSwitch(currentBase: string, nextKind: AIServiceKind): string {
  if (isLocalAiKind(nextKind)) return '';
  if (nextKind === 'deepseek') return DEEPSEEK_BASE_URL;
  const trimmed = currentBase.trim().replace(/\/+$/, '');
  if (!trimmed || KNOWN_DEFAULT_BASES.includes(trimmed)) {
    return defaultBaseForKind(nextKind);
  }
  return trimmed;
}

/** Mirror windows_app.ai_services.resolve_service key-reuse condition. */
export function requiresNewApiKey(
  draft: { kind: AIServiceKind; base: string },
  initial?: AIServiceProfile
): boolean {
  if (isLocalAiKind(draft.kind)) return false;
  if (!initial || !initial.has_key) return true;
  const cleanDraftBase = draft.kind === 'deepseek' ? DEEPSEEK_BASE_URL : draft.base.trim().replace(/\/+$/, '');
  const cleanInitialBase = (initial.base || '').trim().replace(/\/+$/, '');
  return initial.kind !== draft.kind || cleanInitialBase !== cleanDraftBase;
}

/** Serialize async mutations (e.g. rapid task-route edits) in strict FIFO order without poisoning later tasks. */
export function createSerialQueue() {
  let tail: Promise<unknown> = Promise.resolve();
  return {
    enqueue<T>(task: () => Promise<T>): Promise<T> {
      const next = tail.then(task, task);
      tail = next.catch(() => undefined);
      return next;
    },
  };
}

export function normalizeEffortForKind(kind: AIServiceKind, effort: string | null | undefined): string | null {
  const clean = typeof effort === 'string' ? effort.trim() : '';
  if (!clean) return null;
  return EFFORT_OPTIONS_BY_KIND[kind].includes(clean) ? clean : null;
}

export function parseMaxTokens(raw: string | number | undefined): number | null {
  const text = String(raw ?? '').trim();
  if (!/^\d+$/.test(text)) return null;
  const value = Number(text);
  if (!Number.isInteger(value) || value < MIN_MAX_TOKENS || value > MAX_MAX_TOKENS) return null;
  return value;
}

export interface ServiceDraftInput {
  id: string;
  name: string;
  kind: AIServiceKind;
  base: string;
  model: string;
  effort: string | null;
  maxTokens: number;
  key: string;
}

/**
 * Build the exact service payload expected by windows_app.ai_services.resolve_service.
 * Preserves any unknown extra persisted fields from `initial` (except `has_key`/`key`).
 */
export function buildServicePayload(draft: ServiceDraftInput, initial?: AIServiceProfile): AIServiceProfile {
  const extras: Record<string, unknown> = {};
  if (initial) {
    for (const [k, v] of Object.entries(initial)) {
      if (k === 'has_key' || k === 'key' || k === 'max_tokens' || k === 'enabled') continue;
      extras[k] = v;
    }
  }
  const local = isLocalAiKind(draft.kind);
  const base = local
    ? ''
    : draft.kind === 'deepseek'
    ? DEEPSEEK_BASE_URL
    : draft.base.trim().replace(/\/+$/, '');
  const trimmedKey = local ? '' : draft.key.trim();

  const payload: AIServiceProfile = {
    ...extras,
    id: draft.id,
    name: draft.name.trim(),
    kind: draft.kind,
    base,
    model: draft.model.trim(),
    effort: normalizeEffortForKind(draft.kind, draft.effort),
    maxTokens: draft.maxTokens,
  };
  if (local) {
    payload.key = '';
  } else if (trimmedKey) {
    payload.key = trimmedKey;
  }
  return payload;
}

/** Remove a service profile cleanly, clearing dangling task references and reassigning primary. */
export function removeServiceFromAi(ai: AISettings, id: string): AISettings {
  const services = ai.services.filter((s) => s.id !== id);
  const primary = ai.primary === id ? (services[0]?.id || '') : ai.primary;
  const tasks: AISettings['tasks'] = {};
  for (const [taskKey, entry] of Object.entries(ai.tasks || {}) as Array<[AITaskKey, { service?: string; model?: string } | undefined]>) {
    if (!entry) continue;
    if (entry.service === id) {
      if (entry.model?.trim()) {
        tasks[taskKey] = { model: entry.model.trim() };
      }
      continue;
    }
    const clean: { service?: string; model?: string } = {};
    if (entry.service?.trim()) clean.service = entry.service.trim();
    if (entry.model?.trim()) clean.model = entry.model.trim();
    if (clean.service || clean.model) tasks[taskKey] = clean;
  }
  return { primary, services, tasks };
}

/** Mirror windows_app.ai_services.task_service(config, task). */
export function resolveTaskService(ai: AISettings | undefined, task: AITaskKey): AIServiceProfile | null {
  if (!ai) return null;
  const choice = ai.tasks?.[task];
  const uid = choice?.service?.trim() || ai.primary;
  if (!uid) return null;
  const service = ai.services.find((s) => s.id === uid);
  if (!service) return null;
  const model = choice?.model?.trim() || service.model;
  return { ...service, model };
}

export interface HandoutDestination {
  id: string;
  kind: AIServiceKind;
  base: string;
  model: string;
  effort: string | null;
}

/** Mirror windows_app.materials.destination(task_service(config, 'handout')). */
export function resolveHandoutDestination(ai: AISettings | undefined): HandoutDestination | null {
  const service = resolveTaskService(ai, 'handout');
  if (!service) return null;
  return {
    id: service.id,
    kind: service.kind,
    base: isLocalAiKind(service.kind) ? '' : (service.base || ''),
    model: service.model,
    effort: service.effort ?? null,
  };
}

export function stripTransientAiKeys(ai: AISettings): AISettings {
  return {
    primary: ai.primary,
    tasks: { ...(ai.tasks || {}) },
    services: ai.services.map((s) => {
      const hasKey = Boolean(s.key || s.has_key);
      const clean: Record<string, unknown> = {};
      for (const [k, v] of Object.entries(s)) {
        if (k === 'key') continue;
        clean[k] = v;
      }
      clean.has_key = hasKey;
      return clean as AIServiceProfile;
    }),
  };
}
