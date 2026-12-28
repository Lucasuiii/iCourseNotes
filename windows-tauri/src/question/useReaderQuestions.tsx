import { useEffect, useRef, useState, type RefObject } from 'react';
import type { ReaderFrameHandle, QuestionBridge } from '../components/ReaderFrame';
import type { NoteMeta, ReaderLocationRequest } from '../lib/types';
import { Panel } from './Panel';
import type { Heading, Source, Turn } from './types';
import { useQuestionSession } from './useQuestionSession';

interface ReaderOptions {
  notes: NoteMeta[];
  active: NoteMeta | null;
  reader: RefObject<ReaderFrameHandle | null>;
  dark: boolean;
  jump: (id: string, request: ReaderLocationRequest) => void;
  notify: (message: string) => void;
}

export function useReaderQuestions({ notes, active, reader, dark, jump, notify }: ReaderOptions) {
  const [open, setOpen] = useState(false);
  const [copy, setCopy] = useState(() => localStorage.getItem('questionCopy') !== 'off');
  const [width, setWidth] = useState(() => Number(localStorage.getItem('questionWidth')) || 390);
  const [focus, setFocus] = useState(0);
  const [outline, setOutline] = useState<{ id: string; items: Heading[] }>();
  const [section, setSection] = useState('');
  const noteID = active?.id ?? '';
  const session = useQuestionSession(noteID, notes, open);
  const drag = useRef<number | null>(null);

  useEffect(() => { localStorage.setItem('questionCopy', copy ? 'on' : 'off'); }, [copy]);
  useEffect(() => { localStorage.setItem('questionWidth', String(width)); }, [width]);

  const bridge: QuestionBridge = {
    open, copy,
    receive(msg) {
      if (!active || msg.readerID !== noteID) return;
      if (msg.type === 'questionOutline' && Array.isArray(msg.items)) {
        setSection('');
        setOutline({ id: noteID, items: msg.items });
      } else if (msg.type === 'questionSection' && typeof msg.id === 'string') {
        setSection(msg.id);
      } else if (msg.type === 'questionQuote' && typeof msg.quote === 'string' && msg.quote.trim()) {
        if (msg.copied && !(open && copy)) return;
        session.attach({
          id: crypto.randomUUID(), noteID, title: active.title, quote: msg.quote,
          heading: typeof msg.heading === 'string' ? msg.heading : '',
          anchor: typeof msg.anchor === 'string' ? msg.anchor : undefined,
        });
        setOpen(true);
        if (!msg.copied) setFocus(n => n + 1);
      }
    },
  };

  function onJump(source: Source) {
    const line = source.quote.split(/\r?\n/).find(line => line.trim()) ?? '';
    jump(source.noteID, {
      query: line.replaceAll('$', '').slice(0, 240),
      heading: source.heading,
      questionAnchor: source.anchor,
    });
  }

  function onHeading(heading: Heading, index: number) {
    reader.current?.openLocation({ position: { heading: heading.title, index, offset: 0, fraction: 0 } });
  }

  function onSave(turn: Turn) {
    if (!turn.answer || Array.from(turn.answer).length > 8000) {
      notify('批注需要 1 至 8000 字的回答。');
      return;
    }
    const source = turn.sources.find(item => !item.replyID && item.noteID);
    const origin = source?.noteID ?? turn.origin ?? session.current.contextID ?? session.current.noteID;
    if (origin !== noteID) {
      if (source) onJump(source);
      else jump(origin, {});
      notify('请在原文加载后再次点击保存批注。');
    } else if (!reader.current?.draftAnswer(noteID, turn.answer, source?.anchor)) {
      notify('请先打开原文中要关联的段落。');
    }
  }

  const resize = (value: number) => setWidth(Math.min(620, Math.max(320, value)));
  const dock = open && active && (
    <div className="question-dock" style={{ width }}>
      <div className="resize-handle" role="separator" aria-orientation="vertical" aria-label="提问面板宽度"
        aria-valuenow={width} aria-valuemin={320} aria-valuemax={620} tabIndex={0}
        onPointerDown={e => {
          drag.current = e.clientX + e.currentTarget.parentElement!.offsetWidth;
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={e => { if (drag.current !== null) resize(drag.current - e.clientX); }}
        onLostPointerCapture={() => { drag.current = null; }}
        onKeyDown={e => {
          if (e.key === 'ArrowLeft') resize(width + 16);
          if (e.key === 'ArrowRight') resize(width - 16);
        }}
      />
      <Panel {...{ session, notes, noteID, section, focus, dark, copy, setCopy, onJump, onHeading, onSave }}
        headings={outline?.id === noteID ? outline.items : []} onClose={() => setOpen(false)} />
    </div>
  );
  return { bridge, dock, toggle: () => setOpen(value => !value) };
}
