export interface NoteIdentityTarget {
  id?: string | null;
  sub_id?: string | number | null;
}

export interface NoteIdentityAnnotation {
  note_id?: string | null;
  lecture_key?: string | null;
  deleted_at?: number | null;
}

export interface NoteIdentityApi {
  canonical(id: unknown): string;
  published(id: unknown): string;
  lectureKeyOf(note?: NoteIdentityTarget | null, readerID?: string | null): string;
  isIsolated(id: unknown): boolean;
  matchesAnnotation(ann?: NoteIdentityAnnotation | null, note?: NoteIdentityTarget | null, readerID?: string | null): boolean;
}
