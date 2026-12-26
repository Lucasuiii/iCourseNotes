import '../../../frontend/reader/note-identity.js';
import type { NoteIdentityApi } from '../../../frontend/reader/note-identity.js';

export type { NoteIdentityApi, NoteIdentityTarget } from '../../../frontend/reader/note-identity.js';

interface GlobalWithICS {
  ICS?: {
    noteIdentity?: NoteIdentityApi;
  };
}

const root = (typeof window !== 'undefined' ? window : globalThis) as unknown as GlobalWithICS;
const api = root.ICS?.noteIdentity;
if (!api) {
  throw new Error('ICS.noteIdentity failed to initialize from frontend/reader/note-identity.js');
}

export const noteIdentity: NoteIdentityApi = api;
export const canonical = api.canonical;
export const published = api.published;
export const lectureKeyOf = api.lectureKeyOf;
export const isIsolated = api.isIsolated;
