import { act, createElement } from 'react';
import { createRoot, type Root } from 'react-dom/client';

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export function mountHook<T, P>(useHook: (props: P) => T, initialProps: P) {
  let latest!: T;
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root: Root = createRoot(container);

  function Harness({ props }: { props: P }) {
    latest = useHook(props);
    return null;
  }

  const render = (props: P) => {
    act(() => {
      root.render(createElement(Harness, { props }));
    });
  };

  render(initialProps);

  return {
    get current(): T {
      return latest;
    },
    rerender: render,
    unmount() {
      act(() => {
        root.unmount();
      });
      container.remove();
    },
  };
}
