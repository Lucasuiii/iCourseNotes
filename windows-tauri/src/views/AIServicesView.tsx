import { useEffect, useState } from 'react';
import { Plus, Sparkles, Trash2 } from 'lucide-react';
import { isLocalAiKind } from '../lib/aiContract';
import type { AIServiceProfile, AISettings, AITaskKey } from '../lib/types';

const TASK_LABELS: Array<{ key: AITaskKey; label: string; desc: string }> = [
  { key: 'summary', label: '课程摘要', desc: '主结构化笔记成稿' },
  { key: 'review', label: '理论复核', desc: '推导与定理完整性校验' },
  { key: 'revision', label: '笔记修订', desc: '复核问题自动修订' },
  { key: 'vision', label: '读图与配图', desc: '板书与幻灯片多模态理解' },
  { key: 'transcript', label: '转录疑点复核', desc: '专有名词与公式纠错' },
  { key: 'handout', label: '讲义润色', desc: '本地 PDF 讲义补充版本' },
];

interface AIServicesViewProps {
  ai: AISettings;
  agyAvailable: boolean;
  agyEnabled: boolean;
  agyModel: string;
  onToggleAgy: (enabled: boolean) => Promise<void>;
  onChangeAgyModel: (model: string) => Promise<void>;
  onEditService: (service?: AIServiceProfile) => void;
  onDeleteService: (id: string) => Promise<void>;
  onSetPrimary: (id: string) => Promise<void>;
  onSetTaskRoute: (task: AITaskKey, patch: { service?: string; model?: string }) => Promise<void>;
}

export function AIServicesView({
  ai,
  agyAvailable,
  agyEnabled,
  agyModel,
  onToggleAgy,
  onChangeAgyModel,
  onEditService,
  onDeleteService,
  onSetPrimary,
  onSetTaskRoute,
}: AIServicesViewProps) {
  const [agyModelDraft, setAgyModelDraft] = useState(agyModel);
  const [modelDrafts, setModelDrafts] = useState<Partial<Record<AITaskKey, string>>>({});

  useEffect(() => {
    setAgyModelDraft(agyModel);
  }, [agyModel]);

  useEffect(() => {
    const next: Partial<Record<AITaskKey, string>> = {};
    for (const task of TASK_LABELS) {
      next[task.key] = ai.tasks?.[task.key]?.model || '';
    }
    setModelDrafts(next);
  }, [ai.tasks]);

  const commitAgyModel = async () => {
    const clean = agyModelDraft.trim();
    if (clean === agyModel) return;
    try {
      await onChangeAgyModel(clean);
    } catch {
      setAgyModelDraft(agyModel);
    }
  };

  const commitTaskModel = async (taskKey: AITaskKey) => {
    const entry = ai.tasks?.[taskKey];
    const savedModel = entry?.model || '';
    const nextModel = (modelDrafts[taskKey] ?? savedModel).trim();
    if (nextModel === savedModel) return;
    try {
      await onSetTaskRoute(taskKey, { service: entry?.service || '', model: nextModel });
    } catch {
      setModelDrafts((prev) => ({ ...prev, [taskKey]: savedModel }));
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">AI 服务</h1>
          <p className="page-subtitle">配置命名的 API 或本机命令行服务，并按任务精细分配服务与独立模型覆盖（自动保存）</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => onEditService()}>
          <Plus size={14} /> 添加服务
        </button>
      </div>

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">Antigravity 本机成稿</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              免 API Key 复用本机 Antigravity CLI，仅传递脱敏文本与合规路径
            </div>
          </div>
          <div className="row" style={{ gap: 10 }}>
            <span className={`pill ${agyAvailable ? 'pill-ok' : 'pill-muted'}`}>
              {agyAvailable ? 'CLI 已就绪' : '未检测到'}
            </span>
            <input
              type="checkbox"
              className="switch"
              checked={agyEnabled}
              onChange={(e) => void onToggleAgy(e.target.checked)}
              aria-label="启用 Antigravity 本机成稿"
            />
          </div>
        </div>
        {agyEnabled && (
          <div className="row" style={{ gap: 10 }}>
            <span className="field-label" style={{ whiteSpace: 'nowrap' }}>默认模型档位</span>
            <input
              className="input mono"
              style={{ maxWidth: 320 }}
              value={agyModelDraft}
              onChange={(e) => setAgyModelDraft(e.target.value)}
              onBlur={() => void commitAgyModel()}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.currentTarget.blur();
                }
              }}
              placeholder="gemini-4-neon-medium"
            />
          </div>
        )}
      </section>

      <section className="card">
        <div className="row-between" style={{ marginBottom: 12 }}>
          <h3 className="section-heading">已配置服务</h3>
          <span className="field-hint">{ai.services.length} 个服务</span>
        </div>

        <div className="stack" style={{ gap: 8 }}>
          {ai.services.map((srv) => {
            const isPrimary = ai.primary === srv.id;
            const local = isLocalAiKind(srv.kind);
            return (
              <div
                key={srv.id}
                className="card-subtle row-between"
                style={{ borderColor: isPrimary ? 'var(--accent-border)' : 'var(--border)' }}
              >
                <div className="row" style={{ gap: 10 }}>
                  <input
                    type="radio"
                    name="primary-ai-service"
                    checked={isPrimary}
                    onChange={() => void onSetPrimary(srv.id)}
                    aria-label={`设为默认：${srv.name}`}
                  />
                  <div>
                    <div className="row" style={{ gap: 7 }}>
                      <span style={{ fontWeight: 600 }}>{srv.name}</span>
                      {isPrimary && <span className="pill pill-accent">默认</span>}
                      <span className="pill pill-muted mono" style={{ fontSize: 10 }}>{srv.kind}</span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                      模型 <span className="mono">{srv.model}</span>
                      {srv.effort ? ` · 推理强度 ${srv.effort}` : ''}
                      {!local && srv.maxTokens ? ` · 上限 ${srv.maxTokens}` : ''}
                      {local ? ' · 本机命令行（免密钥）' : srv.has_key ? ' · 凭据已就绪' : ' · 未配置密钥'}
                    </div>
                  </div>
                </div>
                <div className="row">
                  <button type="button" className="btn btn-sm" onClick={() => onEditService(srv)}>
                    配置
                  </button>
                  {!isPrimary && ai.services.length > 1 && (
                    <button
                      type="button"
                      className="icon-btn"
                      title="删除服务"
                      onClick={() => void onDeleteService(srv.id)}
                    >
                      <Trash2 size={14} />
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="card">
        <div className="row" style={{ gap: 7, marginBottom: 12 }}>
          <Sparkles size={15} style={{ color: 'var(--accent)' }} />
          <h3 className="section-heading">按任务分配路由</h3>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>任务</th>
              <th style={{ width: 230 }}>使用服务</th>
              <th style={{ width: 210 }}>独立模型覆盖（可选）</th>
            </tr>
          </thead>
          <tbody>
            {TASK_LABELS.map((task) => {
              const entry = ai.tasks?.[task.key];
              const serviceId = entry?.service || '';
              const savedModel = entry?.model || '';
              const modelOverride = modelDrafts[task.key] ?? savedModel;
              return (
                <tr key={task.key}>
                  <td>
                    <div style={{ fontWeight: 600 }}>{task.label}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>{task.desc}</div>
                  </td>
                  <td>
                    <select
                      className="select"
                      value={serviceId}
                      onChange={(e) => void onSetTaskRoute(task.key, { service: e.target.value, model: modelOverride })}
                    >
                      <option value="">跟随默认服务</option>
                      {ai.services.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <input
                      className="input mono"
                      placeholder="留空沿用服务默认模型"
                      value={modelOverride}
                      onChange={(e) => setModelDrafts((prev) => ({ ...prev, [task.key]: e.target.value }))}
                      onBlur={() => void commitTaskModel(task.key)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                          e.currentTarget.blur();
                        }
                      }}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
    </>
  );
}
