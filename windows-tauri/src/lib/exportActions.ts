import type { AnnotationItem, NoteMeta, ToastMessage } from './types';

export function sanitizeFilename(name: string): string {
  return name.replace(/[\\/:*?"<>|\x00-\x1f]+/g, '_').replace(/\s+/g, ' ').trim() || 'export';
}

export interface NoteExportOptions {
  scope: 'current' | 'course' | 'all';
  format: 'markdown' | 'pdf' | 'merged-pdf';
  includeAnnotations: boolean;
  includeHandout: boolean;
  includeFigures: boolean;
  includeTranscript: boolean;
}

export interface ExportActionResult {
  text: string;
  kind: ToastMessage['kind'];
}

export interface ExportPayloadResponse {
  note: Record<string, unknown>;
  annotations: AnnotationItem[];
  stem: string;
}

export interface ExportDeps {
  callRpc: <T = unknown>(method: string, params?: Record<string, unknown>) => Promise<T>;
  saveFile: (opts: { title?: string; default_name?: string; extensions?: string[] }) => Promise<string | null>;
  pickDirectory: (title?: string) => Promise<string | null>;
  exportNotePdf: (payload: Record<string, unknown>, options: Record<string, unknown>, outputPath: string) => Promise<string>;
  exportBatchPdf: (
    jobs: Array<{
      payload: Record<string, unknown>;
      options: Record<string, unknown>;
      output_path: string;
      no_overwrite?: boolean;
    }>
  ) => Promise<string[]>;
  exportMergedPdf: (
    entries: Array<{ note: Record<string, unknown>; payload: Record<string, unknown>; options: Record<string, unknown> }>,
    outputPath: string
  ) => Promise<string>;
  exportAnnotationSummaryPdf: (items: AnnotationItem[], title: string, outputPath: string) => Promise<string>;
}

export async function executeNoteExport(
  opts: NoteExportOptions,
  notes: NoteMeta[],
  currentNote: NoteMeta | null,
  deps: ExportDeps
): Promise<ExportActionResult | null> {
  const scopeNotes =
    opts.scope === 'current'
      ? currentNote
        ? [currentNote]
        : []
      : opts.scope === 'course'
      ? currentNote
        ? notes.filter((n) => n.course_id === currentNote.course_id)
        : []
      : notes;

  if (scopeNotes.length === 0) {
    return { text: '当前范围没有可导出的笔记', kind: 'info' };
  }

  if (opts.format === 'markdown') {
    if (opts.scope === 'current' && currentNote) {
      const target = await deps.saveFile({
        title: '导出 Markdown 笔记',
        default_name: `${sanitizeFilename(`${currentNote.course_title}-${currentNote.title}`)}.md`,
        extensions: ['md'],
      });
      if (!target) return null;
      await deps.callRpc('notes.export_markdown', {
        note_id: currentNote.id,
        path: target,
        include_annotations: opts.includeAnnotations,
        handouts: opts.includeHandout,
        images: opts.includeFigures,
        transcript: opts.includeTranscript,
      });
      return { text: `已导出至 ${target}`, kind: 'success' };
    }
    const dir = await deps.pickDirectory('选择批量导出目录');
    if (!dir) return null;
    const res = await deps.callRpc<{ count: number }>('notes.export_markdown_batch', {
      note_ids: scopeNotes.map((n) => n.id),
      directory: dir,
      include_annotations: opts.includeAnnotations,
      handouts: opts.includeHandout,
      images: opts.includeFigures,
      transcript: opts.includeTranscript,
    });
    return { text: `已批量导出 ${res.count} 讲 Markdown 至 ${dir}`, kind: 'success' };
  }

  if (opts.format === 'pdf') {
    if (opts.scope === 'current' && currentNote) {
      const target = await deps.saveFile({
        title: '导出 PDF 笔记',
        default_name: `${sanitizeFilename(`${currentNote.course_title}-${currentNote.title}`)}.pdf`,
        extensions: ['pdf'],
      });
      if (!target) return null;
      const exp = await deps.callRpc<ExportPayloadResponse>('notes.export_payload', {
        note_id: currentNote.id,
        include_annotations: opts.includeAnnotations,
        handouts: opts.includeHandout,
        images: opts.includeFigures,
        transcript: opts.includeTranscript,
      });
      await deps.exportNotePdf(
        exp.note,
        {
          print: true,
          includeAnnotations: opts.includeAnnotations,
          annotations: exp.annotations,
          transcript: opts.includeTranscript,
        },
        target
      );
      return { text: `已导出 PDF 至 ${target}`, kind: 'success' };
    }
    const dir = await deps.pickDirectory('选择批量 PDF 导出目录');
    if (!dir) return null;
    const payloads: ExportPayloadResponse[] = [];
    for (const n of scopeNotes) {
      const exp = await deps.callRpc<ExportPayloadResponse>('notes.export_payload', {
        note_id: n.id,
        include_annotations: opts.includeAnnotations,
        handouts: opts.includeHandout,
        images: opts.includeFigures,
        transcript: opts.includeTranscript,
      });
      payloads.push(exp);
    }
    const planned = await deps.callRpc<{ paths: string[] }>('notes.plan_export_paths', {
      directory: dir,
      notes: payloads.map((p) => p.note),
      suffix: '.pdf',
    });
    const jobs = payloads.map((exp, idx) => ({
      payload: exp.note,
      options: {
        print: true,
        includeAnnotations: opts.includeAnnotations,
        annotations: exp.annotations,
        transcript: opts.includeTranscript,
      },
      output_path: planned.paths[idx],
      no_overwrite: true,
    }));
    const paths = await deps.exportBatchPdf(jobs);
    return { text: `已导出 ${paths.length} 份 PDF 至 ${dir}`, kind: 'success' };
  }

  const defaultName =
    opts.scope === 'course' && currentNote
      ? `${sanitizeFilename(currentNote.course_title)}-合集.pdf`
      : 'iCourseNotes-全部笔记合集.pdf';
  const target = await deps.saveFile({
    title: '导出合并 PDF',
    default_name: defaultName,
    extensions: ['pdf'],
  });
  if (!target) return null;
  const entries = [];
  for (const n of scopeNotes) {
    const exp = await deps.callRpc<ExportPayloadResponse>('notes.export_payload', {
      note_id: n.id,
      include_annotations: opts.includeAnnotations,
      handouts: opts.includeHandout,
      images: opts.includeFigures,
      transcript: opts.includeTranscript,
    });
    entries.push({
      note: exp.note,
      payload: exp.note,
      options: {
        print: true,
        includeAnnotations: opts.includeAnnotations,
        annotations: exp.annotations,
        transcript: opts.includeTranscript,
      },
    });
  }
  await deps.exportMergedPdf(entries, target);
  return { text: `已合并导出 ${entries.length} 讲 PDF 至 ${target}`, kind: 'success' };
}

export async function executeAnnotationSummaryExport(
  payload: { format: string; title: string; items: AnnotationItem[] },
  deps: Pick<ExportDeps, 'callRpc' | 'saveFile' | 'exportAnnotationSummaryPdf'>
): Promise<ExportActionResult | null> {
  if (!payload.items || payload.items.length === 0) {
    return { text: '当前没有可导出的标记', kind: 'info' };
  }
  const safeTitle = sanitizeFilename(payload.title || '课程标记与疑点汇总');
  if (payload.format === 'pdf') {
    const target = await deps.saveFile({
      title: '导出标记汇总 PDF',
      default_name: `${safeTitle}.pdf`,
      extensions: ['pdf'],
    });
    if (!target) return null;
    await deps.exportAnnotationSummaryPdf(payload.items, payload.title || '课程标记与疑点汇总', target);
    return { text: `已导出标记汇总 PDF 至 ${target}`, kind: 'success' };
  }
  const target = await deps.saveFile({
    title: '导出标记汇总 Markdown',
    default_name: `${safeTitle}.md`,
    extensions: ['md'],
  });
  if (!target) return null;
  await deps.callRpc('annotations.export_markdown', {
    path: target,
    items: payload.items,
    title: payload.title || '课程标记与疑点汇总',
  });
  return { text: `已导出标记汇总至 ${target}`, kind: 'success' };
}
