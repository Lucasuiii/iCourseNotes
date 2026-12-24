import { useState } from 'react';
import { Copy, Plus, Trash2 } from 'lucide-react';
import type { CourseItem, SummaryPromptsSnapshot } from '../lib/types';

interface SummaryStylesViewProps {
  prompts: SummaryPromptsSnapshot;
  courses: CourseItem[];
  onSave: (next: SummaryPromptsSnapshot) => void;
}

export function SummaryStylesView({ prompts, courses, onSave }: SummaryStylesViewProps) {
  const [draft, setDraft] = useState<SummaryPromptsSnapshot>(() => structuredClone(prompts));
  const [search, setSearch] = useState('');

  const dirty = JSON.stringify(draft) !== JSON.stringify(prompts);
  const activeProfile = draft.profiles.find((p) => p.id === draft.active_profile_id) || draft.profiles[0];

  const filteredCourses = courses.filter((c) => `${c.title} ${c.id}`.toLowerCase().includes(search.toLowerCase()));

  const createProfile = () => {
    const id = `style-${Date.now()}`;
    setDraft((prev) => ({
      ...prev,
      active_profile_id: id,
      profiles: [...prev.profiles, { id, name: '自定义风格', instructions: '' }],
    }));
  };

  const duplicateProfile = () => {
    if (!activeProfile) return;
    const id = `style-${Date.now()}`;
    setDraft((prev) => ({
      ...prev,
      active_profile_id: id,
      profiles: [
        ...prev.profiles,
        { id, name: `${activeProfile.name} 副本`, instructions: activeProfile.instructions },
      ],
    }));
  };

  const deleteProfile = () => {
    if (!activeProfile || activeProfile.builtin) return;
    setDraft((prev) => {
      const remaining = prev.profiles.filter((p) => p.id !== activeProfile.id);
      return {
        ...prev,
        profiles: remaining,
        active_profile_id: remaining[0]?.id || 'default',
      };
    });
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">摘要风格</h1>
          <p className="page-subtitle">配置全局学术笔记风格与按课程定制的补充指令，修改后统一保存</p>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={duplicateProfile}>
            <Copy size={13} /> 复制当前
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={createProfile}>
            <Plus size={13} /> 新建风格
          </button>
        </div>
      </div>

      {dirty && (
        <div className="scoped-save-bar">
          <span style={{ fontSize: 12.5 }}>摘要风格或课程指令有未保存更改</span>
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setDraft(structuredClone(prompts))}>
              放弃修改
            </button>
            <button type="button" className="btn btn-sm btn-primary" onClick={() => onSave(draft)}>
              保存更改
            </button>
          </div>
        </div>
      )}

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <h3 className="section-heading">全局风格方案</h3>
          {activeProfile && !activeProfile.builtin && (
            <button type="button" className="btn btn-sm btn-danger" onClick={deleteProfile}>
              <Trash2 size={12} /> 删除方案
            </button>
          )}
        </div>

        <div className="row" style={{ flexWrap: 'wrap' }}>
          {draft.profiles.map((p) => (
            <button
              key={p.id}
              type="button"
              className={`btn btn-sm ${p.id === draft.active_profile_id ? 'btn-primary' : ''}`}
              onClick={() => setDraft((prev) => ({ ...prev, active_profile_id: p.id }))}
            >
              {p.name}
            </button>
          ))}
        </div>

        {activeProfile && (
          <>
            <div className="field">
              <span className="field-label">方案名称</span>
              <input
                className="input"
                disabled={activeProfile.builtin}
                value={activeProfile.name}
                onChange={(e) =>
                  setDraft((prev) => ({
                    ...prev,
                    profiles: prev.profiles.map((p) => (p.id === activeProfile.id ? { ...p, name: e.target.value } : p)),
                  }))
                }
              />
            </div>
            <div className="field">
              <div className="row-between">
                <span className="field-label">全局指令 {activeProfile.builtin ? '（内置默认，只读）' : ''}</span>
                <span className="field-hint tabular">{activeProfile.instructions.length} / 2000</span>
              </div>
              <textarea
                className="textarea"
                style={{ minHeight: 110 }}
                maxLength={2000}
                disabled={activeProfile.builtin}
                value={activeProfile.instructions}
                onChange={(e) =>
                  setDraft((prev) => ({
                    ...prev,
                    profiles: prev.profiles.map((p) => (p.id === activeProfile.id ? { ...p, instructions: e.target.value } : p)),
                  }))
                }
              />
            </div>
          </>
        )}
      </section>

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <h3 className="section-heading">按课程定制指令</h3>
          <input
            className="input"
            style={{ width: 220 }}
            placeholder="搜索课程…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <div className="stack" style={{ gap: 10 }}>
          {filteredCourses.map((course) => {
            const val = draft.courses[course.id] || '';
            return (
              <div key={course.id} className="card-subtle stack" style={{ gap: 6 }}>
                <div className="row-between">
                  <span style={{ fontWeight: 600, fontSize: 13 }}>{course.title}</span>
                  <span className="field-hint tabular">{val.length} / 2000</span>
                </div>
                <textarea
                  className="textarea"
                  style={{ minHeight: 58 }}
                  maxLength={2000}
                  placeholder="可选：为此课程追加术语、证明风格或版式偏好…"
                  value={val}
                  onChange={(e) =>
                    setDraft((prev) => ({
                      ...prev,
                      courses: { ...prev.courses, [course.id]: e.target.value },
                    }))
                  }
                />
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
