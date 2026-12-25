import { useEffect, useState } from 'react';
import { FilePlus2, FileText, RotateCcw, Sparkles, Trash2 } from 'lucide-react';
import type { CourseItem, MaterialFile, NoteMeta } from '../lib/types';

interface MaterialsViewProps {
  courses: CourseItem[];
  notes: NoteMeta[];
  materials: Record<string, MaterialFile[]>;
  initialCourseId?: string;
  onAddPdf: (courseId: string) => void;
  onRemovePdf: (courseId: string, fileId: string) => void;
  onPolish: (params: {
    courseId: string;
    fileId: string;
    noteIds: string[];
    pageMode: 'auto' | 'manual';
    pageRange: string;
    textOnly: boolean;
    instructions: string;
  }) => Promise<void> | void;
  onRestoreNote: (noteId: string) => void;
}

export function MaterialsView({
  courses,
  notes,
  materials,
  initialCourseId,
  onAddPdf,
  onRemovePdf,
  onPolish,
  onRestoreNote,
}: MaterialsViewProps) {
  const [courseId, setCourseId] = useState(initialCourseId || courses[0]?.id || '101');
  useEffect(() => {
    if (initialCourseId) {
      setCourseId(initialCourseId);
      setSelectedNotes(new Set());
    }
  }, [initialCourseId]);
  const [pageMode, setPageMode] = useState<'auto' | 'manual'>('auto');
  const [pageRange, setPageRange] = useState('1-8');
  const [textOnly, setTextOnly] = useState(false);
  const [instructions, setInstructions] = useState('');
  const [polishing, setPolishing] = useState(false);
  const courseFiles = materials[courseId] || [];
  const [selectedFileId, setSelectedFileId] = useState(courseFiles[0]?.id || '');
  const courseNotes = notes.filter((n) => String(n.course_id) === String(courseId));
  const [selectedNotes, setSelectedNotes] = useState<Set<string>>(() => new Set(courseNotes.slice(0, 1).map((n) => n.id)));

  const activeFileId = courseFiles.some((f) => f.id === selectedFileId) ? selectedFileId : courseFiles[0]?.id || '';

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">课程资料</h1>
          <p className="page-subtitle">引用本地 PDF 讲义或教材，生成可逆的本机补充阅读版本（不影响云端原文）</p>
        </div>
        <div className="row">
          <select
            className="select"
            style={{ width: 180 }}
            value={courseId}
            onChange={(e) => {
              const next = e.target.value;
              setCourseId(next);
              setSelectedNotes(new Set());
            }}
          >
            {courses.map((c) => (
              <option key={c.id} value={c.id}>{c.title}</option>
            ))}
          </select>
          <button type="button" className="btn btn-primary" onClick={() => onAddPdf(courseId)}>
            <FilePlus2 size={14} /> 添加 PDF…
          </button>
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '1.35fr 0.95fr', gap: 16, alignItems: 'start' }}>
        <div className="stack" style={{ gap: 14 }}>
          <section className="card">
            <h3 className="section-heading" style={{ marginBottom: 10 }}>参考 PDF</h3>
            {courseFiles.length === 0 ? (
              <div style={{ padding: '26px 12px', textAlign: 'center', color: 'var(--text-muted)', fontSize: 13 }}>
                尚未添加该课程的参考 PDF。点击右上角「添加 PDF…」引用本地文件。
              </div>
            ) : (
              <table className="data-table">
                <thead>
                  <tr>
                    <th>文件</th>
                    <th>页数</th>
                    <th>校验</th>
                    <th style={{ width: 44 }} />
                  </tr>
                </thead>
                <tbody>
                  {courseFiles.map((file) => {
                    const active = file.id === activeFileId;
                    return (
                      <tr
                        key={file.id}
                        style={{ background: active ? 'var(--accent-soft)' : undefined, cursor: 'pointer' }}
                        onClick={() => setSelectedFileId(file.id)}
                      >
                        <td>
                          <div className="row" style={{ gap: 7 }}>
                            <FileText size={14} style={{ color: 'var(--accent)' }} />
                            <span style={{ fontWeight: active ? 600 : 500 }}>{file.name}</span>
                          </div>
                        </td>
                        <td className="tabular">{file.pages ?? '—'}</td>
                        <td>
                          <span
                            className={`pill ${
                              file.status === 'missing'
                                ? 'pill-danger'
                                : file.status === 'changed'
                                ? 'pill-warn'
                                : 'pill-ok'
                            }`}
                          >
                            {file.status === 'missing' ? '文件缺失' : file.status === 'changed' ? '文件已变更' : '一致'}
                          </span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="icon-btn"
                            title="移除引用"
                            onClick={(e) => {
                              e.stopPropagation();
                              onRemovePdf(courseId, file.id);
                            }}
                          >
                            <Trash2 size={13} />
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>

          <section className="card">
            <h3 className="section-heading" style={{ marginBottom: 10 }}>选择课次</h3>
            <div className="stack" style={{ gap: 6 }}>
              {courseNotes.map((note) => (
                <div key={note.id} className="card-subtle row-between">
                  <label className="row" style={{ gap: 10, cursor: 'pointer', flex: 1 }}>
                    <input
                      type="checkbox"
                      checked={selectedNotes.has(note.id)}
                      onChange={() =>
                        setSelectedNotes((prev) => {
                          const next = new Set(prev);
                          if (next.has(note.id)) next.delete(note.id);
                          else next.add(note.id);
                          return next;
                        })
                      }
                    />
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 13 }}>{note.title}</div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{note.lecture_date}</div>
                    </div>
                  </label>
                  {note.handout_edition && (
                    <div className="row" style={{ gap: 6 }}>
                      <span className="pill pill-accent">已润色</span>
                      <button type="button" className="btn btn-sm btn-ghost" onClick={() => onRestoreNote(note.id)}>
                        <RotateCcw size={12} /> 恢复原文
                      </button>
                    </div>
                  )}
                </div>
              ))}
              {courseNotes.length === 0 && (
                <div style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>该课程暂无可用笔记。</div>
              )}
            </div>
          </section>
        </div>

        <aside className="card stack" style={{ gap: 14 }}>
          <h3 className="section-heading">讲义润色选项</h3>

          <div className="field">
            <span className="field-label">选页方式</span>
            <div className="segmented-control" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr' }}>
              <button type="button" className={`segmented-item ${pageMode === 'auto' ? 'active' : ''}`} onClick={() => setPageMode('auto')}>
                自动找页
              </button>
              <button type="button" className={`segmented-item ${pageMode === 'manual' ? 'active' : ''}`} onClick={() => setPageMode('manual')}>
                手动选页
              </button>
            </div>
          </div>

          {pageMode === 'manual' && (
            <div className="field">
              <span className="field-label">页码范围（最多 24 页）</span>
              <input className="input mono" value={pageRange} onChange={(e) => setPageRange(e.target.value)} placeholder="1-3, 7" />
            </div>
          )}

          <label className="row-between" style={{ fontSize: 12.5, cursor: 'pointer' }}>
            <span>仅提取文字（不渲染图片）</span>
            <input type="checkbox" className="switch" checked={textOnly} onChange={(e) => setTextOnly(e.target.checked)} />
          </label>

          <div className="field">
            <span className="field-label">补充说明（可选）</span>
            <textarea
              className="textarea"
              placeholder="例如：优先补全定理证明中的边界条件与符号定义。"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
          </div>

          <button
            type="button"
            className="btn btn-primary"
            disabled={!activeFileId || selectedNotes.size === 0 || polishing}
            onClick={async () => {
              if (polishing) return;
              setPolishing(true);
              try {
                await onPolish({
                  courseId,
                  fileId: activeFileId,
                  noteIds: Array.from(selectedNotes),
                  pageMode,
                  pageRange,
                  textOnly,
                  instructions,
                });
              } finally {
                setPolishing(false);
              }
            }}
          >
            <Sparkles size={14} /> {polishing ? '正在生成…' : `生成讲义补充版 (${selectedNotes.size})`}
          </button>
          <div style={{ fontSize: 11.5, color: 'var(--text-faint)', lineHeight: 1.55 }}>
            非纯文字模式优先使用 <code className="mono">pypdfium2</code> 渲染 PDF 页面，避免对 PySide6 QtPdf 的硬依赖。
          </div>
        </aside>
      </div>
    </>
  );
}
