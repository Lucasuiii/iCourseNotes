import { useEffect, useState } from 'react';
import { Plus, Sparkles, Terminal, Trash2 } from 'lucide-react';
import { isLocalAiKind } from '../lib/aiContract';
import type { AIServiceKind, AIServiceProfile, AISettings, AITaskKey, LocalCliAgentStatus } from '../lib/types';

const TASK_LABELS: Array<{ key: AITaskKey; label: string; desc: string }> = [
  { key: 'summary', label: '课程摘要', desc: '主结构化笔记成稿' },
  { key: 'review', label: '理论复核', desc: '推导与定理完整性校验' },
  { key: 'revision', label: '笔记修订', desc: '复核问题自动修订' },
  { key: 'vision', label: '读图与配图', desc: '板书与幻灯片多模态理解' },
  { key: 'transcript', label: '转录疑点复核', desc: '专有名词与公式纠错' },
  { key: 'handout', label: '讲义润色', desc: '本地 PDF 讲义补充版本' },
];

const LOCAL_CLI_ITEMS: ReadonlyArray<{ kind: 'antigravity' | 'claude' | 'codex'; label: string; desc: string }> = [
  { kind: 'antigravity', label: 'Antigravity', desc: '免 API Key 复用本机 Antigravity CLI，仅传递脱敏文本与合规路径' },
  { kind: 'claude', label: 'Claude Code', desc: '复用本机 claude.exe，需提前在本机完成登录' },
  { kind: 'codex', label: 'Codex', desc: '复用本机 codex.exe，需提前在本机完成登录' },
];

interface AIServicesViewProps {
  ai: AISettings;
  agyAvailable: boolean;
  agyEnabled: boolean;
  agyModel: string;
  localCliAgents?: Partial<Record<'antigravity' | 'claude' | 'codex', LocalCliAgentStatus>>;
  onToggleAgy: (enabled: boolean) => Promise<void>;
  onChangeAgyModel: (model: string) => Promise<void>;
  onEditService: (service?: AIServiceProfile) => void;
  onQuickAddLocal?: (kind: 'claude' | 'codex', label: string) => void;
  onDeleteService: (id: string) => Promise<void>;
  onSetPrimary: (id: string) => Promise<void>;
  onSetTaskRoute: (task: AITaskKey, patch: { service?: string; model?: string }) => Promise<void>;
}

export function AIServicesView({
  ai,
  agyAvailable,
  agyEnabled,
  agyModel,
  localCliAgents,
  onToggleAgy,
  onChangeAgyModel,
  onEditService,
  onQuickAddLocal,
  onDeleteService,
  onSetPrimary,
  onSetTaskRoute,
}: AIServicesViewProps) {
  const [agyModelDraft, setAgyModelDraft] = useState(agyModel);
  const [modelDrafts, setModelDrafts] = useState<Partial<Record<AITaskKey, string>>>({});

  const cliStatusFor = (kind: AIServiceKind): LocalCliAgentStatus | undefined => {
    if (kind === 'antigravity') {
      return localCliAgents?.antigravity ?? { available: agyAvailable, path: '', label: 'Antigravity' };
    }
    if (kind === 'claude' || kind === 'codex') {
      return localCliAgents?.[kind];
    }
    return undefined;
  };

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

      <section className="card stack" style={{ gap: 10 }}>
        <div className="row-between">
          <div className="row" style={{ gap: 7 }}>
            <Terminal size={15} style={{ color: 'var(--text-muted)' }} />
            <h3 className="section-heading">本机命令行 AI（免 API Key）</h3>
          </div>
          <span className="field-hint">自动检测本机 CLI 可执行文件</span>
        </div>

        <div className="stack" style={{ gap: 8 }}>
          {LOCAL_CLI_ITEMS.map((item) => {
            const status = cliStatusFor(item.kind);
            const available = Boolean(status?.available);
            const existing = item.kind === 'antigravity' ? undefined : ai.services.find((s) => s.kind === item.kind);
            return (
              <div key={item.kind} className="card-subtle stack" style={{ gap: 10 }}>
                <div className="row-between" style={{ gap: 12 }}>
                  <div>
                    <div style={{ fontWeight: 600, fontSize: 13 }}>{item.label}</div>
                    <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>{item.desc}</div>
                  </div>
                  <div className="row" style={{ gap: 10, flexShrink: 0 }}>
                    <span
                      className={`pill ${available ? 'pill-ok' : 'pill-muted'}`}
                      title={status?.path || (available ? '已检测到可执行文件' : '未在 PATH 或 ~/.local/bin 检测到')}
                    >
                      {available ? 'CLI 已就绪' : '未检测到'}
                    </span>
                    {item.kind === 'antigravity' ? (
                      <input
                        type="checkbox"
                        className="switch"
                        checked={agyEnabled}
                        onChange={(e) => void onToggleAgy(e.target.checked)}
                        aria-label="启用 Antigravity 本机成稿"
                      />
                    ) : existing ? (
                      <button type="button" className="btn btn-sm" onClick={() => onEditService(existing)}>
                        配置
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() =>
                          onQuickAddLocal ? onQuickAddLocal(item.kind as 'claude' | 'codex', item.label) : onEditService()
                        }
                      >
                        <Plus size={12} /> 添加服务
                      </button>
                    )}
                  </div>
                </div>
                {item.kind === 'antigravity' && agyEnabled && (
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
              </div>
            );
          })}
        </div>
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
            const cliStatus = local ? cliStatusFor(srv.kind) : undefined;
            const localHint = cliStatus
              ? cliStatus.available
                ? ' · 本机命令行（CLI 已就绪）'
                : ' · 本机命令行（未检测到 CLI）'
              : ' · 本机命令行（免密钥）';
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
                      {local ? localHint : srv.has_key ? ' · 凭据已就绪' : ' · 未配置密钥'}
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
