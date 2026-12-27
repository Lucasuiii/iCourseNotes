import { useEffect, useRef, useState } from 'react';
import type { Source, Turn } from './types';

export interface TranscriptProps {
  turns: Turn[];
  busy: boolean;
  dark: boolean;
  reveal?: Source | null;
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
  revealReply?: (id: string, block: number) => void;
  webkit?: {
    messageHandlers?: {
      chat?: {
        postMessage: (message: ChatMessage) => void;
      };
    };
  };
}

interface RenderSnapshot {
  turns: Turn[];
  busy: boolean;
}

const ALLOWED_ACTIONS = new Set(['copy', 'favorite', 'save', 'retry', 'link', 'source', 'followUp']);

export function Transcript({ turns, busy, dark, reveal, onAction }: TranscriptProps) {
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const [readySeq, setReadySeq] = useState(0);
  const onActionRef = useRef(onAction);
  onActionRef.current = onAction;
  const darkRef = useRef(dark);
  darkRef.current = dark;
  const mountedRef = useRef(true);
  const lastRef = useRef<RenderSnapshot | null>(null);
  const lastRevealRef = useRef<string | null>(null);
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

    const prev = lastRef.current;
    const tail = turns.length - 1;
    // The session replaces edited turns immutably. Never serialize the whole
    // conversation for each streaming delta.
    const samePrefix = prev && tail >= 0 && prev.turns.length === turns.length &&
      prev.turns[tail].id === turns[tail].id && prev.turns.every((t, i) => i === tail || t === turns[i]);
    if (samePrefix && prev.busy === busy && prev.turns[tail] === turns[tail]) return;
    lastRef.current = { turns, busy };
    win.update(JSON.stringify(samePrefix ? turns[tail] : turns), busy);
  }, [readySeq, turns, busy]);

  useEffect(() => {
    if (readySeq === 0 || !reveal?.replyID || lastRevealRef.current === reveal.id) return;
    const win = getWin();
    if (!win || typeof win.revealReply !== 'function') return;
    lastRevealRef.current = reveal.id;
    win.revealReply(reveal.replyID, reveal.replyBlock ?? -1);
  }, [readySeq, reveal]);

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
