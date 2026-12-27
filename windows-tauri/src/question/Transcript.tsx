import { useEffect, useRef, useState } from 'react';
import type { Turn } from './types';

export interface TranscriptProps {
  turns: Turn[];
  busy: boolean;
  dark: boolean;
  onAction: (action: string, id: string, value: string) => void;
}

interface ChatMessage {
  action?: unknown;
  id?: unknown;
  value?: unknown;
}

interface ChatWindow extends Window {
  update?: (turns: string | Turn[] | Turn, busy: boolean) => void;
  setTheme?: (mode: 'light' | 'dark') => void;
  webkit?: {
    messageHandlers?: {
      chat?: {
        postMessage: (message: ChatMessage) => void;
      };
    };
  };
}

interface RenderSnapshot {
  ids: string[];
  json: string[];
  busy: boolean;
}

const ALLOWED_ACTIONS = new Set(['copy', 'favorite', 'save', 'retry', 'link', 'source']);

export function Transcript({ turns, busy, dark, onAction }: TranscriptProps) {
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [readySeq, setReadySeq] = useState(0);
  const onActionRef = useRef(onAction);
  onActionRef.current = onAction;
  const darkRef = useRef(dark);
  darkRef.current = dark;
  const mountedRef = useRef(true);
  const lastRef = useRef<RenderSnapshot | null>(null);
  const postMessageRef = useRef<((raw: ChatMessage) => void) | null>(null);

  if (!postMessageRef.current) {
    postMessageRef.current = (raw: ChatMessage) => {
      if (!mountedRef.current || !raw || typeof raw !== 'object') return;
      const action = raw.action;
      const id = raw.id;
      if (typeof action !== 'string' || !ALLOWED_ACTIONS.has(action)) return;
      if (typeof id !== 'string' || !id) return;
      const value = typeof raw.value === 'string' ? raw.value : '';
      onActionRef.current(action, id, value);
    };
  }

  const getWin = (): ChatWindow | null => {
    try {
      return iframeRef.current?.contentWindow as ChatWindow | null;
    } catch {
      return null;
    }
  };

  const applyTheme = (win: ChatWindow, isDark: boolean) => {
    const mode = isDark ? 'dark' : 'light';
    if (typeof win.setTheme === 'function') {
      win.setTheme(mode);
    } else if (win.document?.documentElement) {
      win.document.documentElement.dataset.theme = mode;
    }
  };

  const attachBridge = (win: ChatWindow) => {
    const postMessage = postMessageRef.current!;
    if (win.webkit?.messageHandlers?.chat?.postMessage === postMessage) {
      return;
    }
    win.webkit = {
      ...(win.webkit ?? {}),
      messageHandlers: {
        ...(win.webkit?.messageHandlers ?? {}),
        chat: { postMessage },
      },
    };
    lastRef.current = null;
    applyTheme(win, darkRef.current);
    setReadySeq((seq) => seq + 1);
  };

  const handleLoad = () => {
    const win = getWin();
    if (!win) return;
    attachBridge(win);
  };

  useEffect(() => {
    mountedRef.current = true;
    const win = getWin();
    if (win && typeof win.update === 'function') {
      attachBridge(win);
    }
    return () => {
      mountedRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (readySeq === 0) return;
    const win = getWin();
    if (!win) return;
    applyTheme(win, dark);
  }, [readySeq, dark]);

  useEffect(() => {
    if (readySeq === 0) return;
    const win = getWin();
    if (!win || typeof win.update !== 'function') return;

    const isBusy = Boolean(busy);
    const ids = turns.map((t) => t.id);
    const json = turns.map((t) => JSON.stringify(t));
    const prev = lastRef.current;

    if (prev && turns.length > 0 && prev.json.length === turns.length) {
      const tailIdx = turns.length - 1;
      let prefixMatch = prev.ids[tailIdx] === ids[tailIdx];
      for (let i = 0; prefixMatch && i < tailIdx; i += 1) {
        if (prev.json[i] !== json[i]) prefixMatch = false;
      }
      if (prefixMatch) {
        if (prev.busy === isBusy && prev.json[tailIdx] === json[tailIdx]) return;
        lastRef.current = { ids, json, busy: isBusy };
        win.update(json[tailIdx], isBusy);
        return;
      }
    }

    if (
      prev &&
      prev.busy === isBusy &&
      prev.json.length === json.length &&
      prev.json.every((entry, i) => entry === json[i])
    ) {
      return;
    }

    lastRef.current = { ids, json, busy: isBusy };
    win.update(`[${json.join(',')}]`, isBusy);
  }, [readySeq, turns, busy]);

  return (
    <iframe
      ref={iframeRef}
      className="question-transcript"
      title="随读提问对话"
      src="/reader/chat.html"
      sandbox="allow-scripts allow-same-origin"
      referrerPolicy="no-referrer"
      onLoad={handleLoad}
      style={{
        flex: 1,
        minHeight: 0,
        width: '100%',
        border: 0,
        background: 'transparent',
        display: 'block',
      }}
    />
  );
}
