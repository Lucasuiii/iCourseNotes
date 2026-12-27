import type { NoteMeta } from '../lib/types';

export interface Source {
  id: string;
  noteID: string;
  title: string;
  quote: string;
  heading: string;
  anchor?: string;
  replyID?: string;
  replyBlock?: number;
}
export interface Turn {
  id: string;
  question: string;
  sources: Source[];
  model: string;
  answer: string;
  tools: string[];
  activity?: string;
  reasoning?: string;
  references: Source[];
  favorite: boolean;
  error?: string;
  origin?: string;
  elapsedMS?: number;
  contextNotes?: string[];
  reused?: boolean;
  webSources?: string[];
  cachedTokens?: number;
}
export interface Thread {
  id: string;
  noteID: string;
  title: string;
  updated: number;
  archived: boolean;
  draft: string;
  sources: Source[];
  turns: Turn[];
  contextID?: string;
  nativeSession?: string;
  scope: string;
  extras: string[];
  transcript: boolean;
  annotations: boolean;
  figures: boolean;
  web: boolean;
}
export interface Model {
  id: string;
  label: string;
  kind: string;
  model: string;
  efforts: string[];
}
export interface Heading { id: string; title: string; level: number; preview: string }

export interface Session {
  ready: boolean;
  busy: boolean;
  notice: string;
  current: Thread;
  threads: Thread[];
  models: Model[];
  usage: number;
  lastWindow?: number;
  patch(changes: Partial<Thread>): void;
  attach(source: Source): void;
  create(noteID: string): void;
  select(id: string): void;
  rename(id: string, title: string): void;
  archive(id: string, archived: boolean): void;
  remove(id: string): void;
  favorite(turnId: string): void;
  send(model: Model, effort: string, retry?: boolean): void;
  stop(): void;
  refreshModels(): void;
}

export interface PanelProps {
  session: Session;
  notes: NoteMeta[];
  noteID: string;
  headings: Heading[];
  section: string;
  focus: number;
  dark: boolean;
  copy: boolean;
  setCopy(value: boolean): void;
  onClose(): void;
  onJump(source: Source): void;
  onHeading(heading: Heading, index: number): void;
  onSave(turn: Turn): void;
}
