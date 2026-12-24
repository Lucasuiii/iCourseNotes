import { describe, expect, it } from 'vitest';
import {
  buildServicePayload,
  createSerialQueue,
  DEEPSEEK_BASE_URL,
  EFFORT_OPTIONS_BY_KIND,
  nextBaseForKindSwitch,
  parseMaxTokens,
  removeServiceFromAi,
  requiresNewApiKey,
  resolveHandoutDestination,
  stripTransientAiKeys,
} from './aiContract';
import type { AISettings } from './types';

describe('aiContract backend alignment', () => {
  it('builds valid payloads for all 6 authoritative service kinds', () => {
    const openai = buildServicePayload({
      id: 's-openai',
      name: 'OpenAI',
      kind: 'openai',
      base: 'https://api.openai.com/v1/',
      model: 'gpt-4.1',
      effort: 'medium',
      maxTokens: 8192,
      key: 'sk-openai',
    });
    expect(openai).toEqual({
      id: 's-openai',
      name: 'OpenAI',
      kind: 'openai',
      base: 'https://api.openai.com/v1',
      model: 'gpt-4.1',
      effort: null,
      maxTokens: 8192,
      key: 'sk-openai',
    });

    const anthropic = buildServicePayload({
      id: 's-anth',
      name: 'Anthropic',
      kind: 'anthropic',
      base: 'https://api.anthropic.com/',
      model: 'claude-sonnet-4-20250514',
      effort: 'high',
      maxTokens: 16384,
      key: 'sk-ant',
    });
    expect(anthropic.base).toBe('https://api.anthropic.com');
    expect(anthropic.effort).toBeNull();
    expect(anthropic.maxTokens).toBe(16384);

    const deepseek = buildServicePayload({
      id: 's-ds',
      name: 'DeepSeek',
      kind: 'deepseek',
      base: 'https://api.deepseek.com',
      model: 'deepseek-reasoner',
      effort: 'medium', // Unsupported by DeepSeek backend -> coerced to null
      maxTokens: 8192,
      key: 'sk-ds',
    });
    expect(deepseek.base).toBe(DEEPSEEK_BASE_URL);
    expect(deepseek.effort).toBeNull();
    expect(EFFORT_OPTIONS_BY_KIND.deepseek).not.toContain('medium');
    expect(
      buildServicePayload({
        id: 's-ds',
        name: 'DeepSeek',
        kind: 'deepseek',
        base: DEEPSEEK_BASE_URL,
        model: 'deepseek-reasoner',
        effort: 'high',
        maxTokens: 8192,
        key: '',
      }).effort
    ).toBe('high');

    for (const kind of ['antigravity', 'claude', 'codex'] as const) {
      const local = buildServicePayload({
        id: `s-${kind}`,
        name: kind,
        kind,
        base: 'https://should-be-cleared.example.com',
        model: kind === 'antigravity' ? 'gemini-4-neon-medium' : 'model-1',
        effort: kind === 'antigravity' ? 'high' : 'medium',
        maxTokens: 8192,
        key: 'should-be-cleared',
      });
      expect(local.base).toBe('');
      expect(local.key).toBe('');
      expect(local.maxTokens).toBe(8192);
      expect(local.effort).toBe(kind === 'antigravity' ? null : 'medium');
    }
  });

  it('omits empty key on edit and preserves unknown persisted fields', () => {
    const edited = buildServicePayload(
      {
        id: 's1',
        name: 'Updated',
        kind: 'openai',
        base: 'https://api.example.com/v1',
        model: 'gpt-4.1',
        effort: null,
        maxTokens: 12000,
        key: '   ',
      },
      {
        id: 's1',
        name: 'Old',
        kind: 'openai',
        base: 'https://api.example.com/v1',
        model: 'gpt-4o',
        maxTokens: 8192,
        has_key: true,
        jsonMode: true,
      }
    );
    expect('key' in edited).toBe(false);
    expect('has_key' in edited).toBe(false);
    expect(edited.jsonMode).toBe(true);
    expect(edited.maxTokens).toBe(12000);
  });

  it('validates maxTokens bounds matching desktop_api.validate_model_options', () => {
    expect(parseMaxTokens('255')).toBeNull();
    expect(parseMaxTokens('131073')).toBeNull();
    expect(parseMaxTokens('8192.5')).toBeNull();
    expect(parseMaxTokens('8192')).toBe(8192);
    expect(parseMaxTokens(131072)).toBe(131072);
  });

  it('resolves handout destination with independent tasks.handout.model override', () => {
    const ai: AISettings = {
      primary: 's-ds',
      services: [
        {
          id: 's-ds',
          name: 'DeepSeek',
          kind: 'deepseek',
          base: DEEPSEEK_BASE_URL,
          model: 'deepseek-reasoner',
          effort: 'high',
          maxTokens: 8192,
          has_key: true,
        },
        {
          id: 's-agy',
          name: 'Antigravity',
          kind: 'antigravity',
          base: '',
          model: 'gemini-4-neon-medium',
          effort: null,
          maxTokens: 8192,
        },
      ],
      tasks: {
        handout: { service: 's-ds', model: 'deepseek-chat' },
      },
    };
    expect(resolveHandoutDestination(ai)).toEqual({
      id: 's-ds',
      kind: 'deepseek',
      base: DEEPSEEK_BASE_URL,
      model: 'deepseek-chat',
      effort: 'high',
    });

    const localHandout: AISettings = {
      ...ai,
      tasks: { handout: { service: 's-agy', model: 'gemini-4-neon-low' } },
    };
    expect(resolveHandoutDestination(localHandout)).toEqual({
      id: 's-agy',
      kind: 'antigravity',
      base: '',
      model: 'gemini-4-neon-low',
      effort: null,
    });
  });

  it('removes deleted service cleanly and strips transient keys', () => {
    const ai: AISettings = {
      primary: 's1',
      services: [
        { id: 's1', name: 'A', kind: 'openai', base: 'https://api.example.com/v1', model: 'm1', key: 'sk-1', maxTokens: 8192 },
        { id: 's2', name: 'B', kind: 'claude', base: '', model: 'claude-sonnet-4', maxTokens: 8192 },
      ],
      tasks: {
        summary: { service: 's1' },
        handout: { service: 's1', model: 'm-override' },
        review: { service: 's2' },
      },
    };
    const afterDelete = removeServiceFromAi(ai, 's1');
    expect(afterDelete.primary).toBe('s2');
    expect(afterDelete.services.map((s) => s.id)).toEqual(['s2']);
    expect(afterDelete.tasks.summary).toBeUndefined();
    expect(afterDelete.tasks.handout).toEqual({ model: 'm-override' });
    expect(afterDelete.tasks.review).toEqual({ service: 's2' });

    const clean = stripTransientAiKeys(ai);
    expect('key' in clean.services[0]).toBe(false);
    expect(clean.services[0].has_key).toBe(true);
  });

  it('switches default base URLs safely across protocols and flags key re-entry', () => {
    expect(nextBaseForKindSwitch('https://api.openai.com/v1', 'anthropic')).toBe('https://api.anthropic.com');
    expect(nextBaseForKindSwitch('https://api.anthropic.com', 'deepseek')).toBe(DEEPSEEK_BASE_URL);
    expect(nextBaseForKindSwitch(DEEPSEEK_BASE_URL, 'claude')).toBe('');
    expect(nextBaseForKindSwitch('', 'openai')).toBe('https://api.openai.com/v1');
    // Custom proxy URL is preserved when switching between OpenAI & Anthropic compatible APIs.
    expect(nextBaseForKindSwitch('https://proxy.example.com/v1', 'anthropic')).toBe('https://proxy.example.com/v1');

    const savedOpenAi = {
      id: 's1',
      name: 'OpenAI',
      kind: 'openai' as const,
      base: 'https://api.openai.com/v1',
      model: 'gpt-4.1',
      has_key: true,
    };
    expect(requiresNewApiKey({ kind: 'openai', base: 'https://api.openai.com/v1/' }, savedOpenAi)).toBe(false);
    expect(requiresNewApiKey({ kind: 'anthropic', base: 'https://api.anthropic.com' }, savedOpenAi)).toBe(true);
    expect(requiresNewApiKey({ kind: 'openai', base: 'https://other.example.com/v1' }, savedOpenAi)).toBe(true);
    expect(requiresNewApiKey({ kind: 'claude', base: '' }, savedOpenAi)).toBe(false);
  });

  it('serializes rapid consecutive AI route mutations without clobbering or poisoning queue', async () => {
    const queue = createSerialQueue();
    let state: Record<string, string> = {};
    const order: string[] = [];

    const first = queue.enqueue(async () => {
      await new Promise((r) => setTimeout(r, 20));
      state = { ...state, summary: 's1' };
      order.push('first');
    });
    const failing = queue.enqueue(async () => {
      order.push('failing');
      throw new Error('simulated failure');
    });
    const second = queue.enqueue(async () => {
      state = { ...state, handout: 's2' };
      order.push('second');
    });

    await first;
    await expect(failing).rejects.toThrow('simulated failure');
    await second;

    expect(order).toEqual(['first', 'failing', 'second']);
    expect(state).toEqual({ summary: 's1', handout: 's2' });
  });
});
