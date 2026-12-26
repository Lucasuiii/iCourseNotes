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

/** Monotonic token guard so stale async search/load responses cannot overwrite newer state. */
export function createLatestRequestGuard() {
  let seq = 0;
  return {
    next(): number {
      seq += 1;
      return seq;
    },
    invalidate(): void {
      seq += 1;
    },
    isCurrent(token: number): boolean {
      return token === seq;
    },
  };
}
