import { describe, expect, it } from 'vitest';
import { createLatestRequestGuard, createSerialQueue } from './asyncControl';

describe('async search latest-request guard', () => {
  it('invalidates stale responses after rapid input, clear, or term switch', () => {
    const guard = createLatestRequestGuard();
    const t1 = guard.next();
    const t2 = guard.next();
    expect(guard.isCurrent(t1)).toBe(false);
    expect(guard.isCurrent(t2)).toBe(true);

    // Clearing search or switching term invalidates in-flight t2.
    guard.invalidate();
    expect(guard.isCurrent(t2)).toBe(false);

    const t3 = guard.next();
    expect(guard.isCurrent(t3)).toBe(true);
    expect(guard.isCurrent(t2)).toBe(false);
  });
});

describe('serial queue', () => {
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
