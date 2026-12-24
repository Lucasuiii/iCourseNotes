import { Plus, Sparkles, Trash2 } from 'lucide-react';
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
  onEditService: (service?: AIServiceProfile) => void;
  onDeleteService: (id: string) => void;
  onSetPrimary: (id: string) => void;
  onSetRoute: (task: AITaskKey, serviceId: string) => void;
}

export function AIServicesView({
  ai,
  agyAvailable,
  onEditService,
  onDeleteService,
  onSetPrimary,
  onSetRoute,
}: AIServicesViewProps) {
  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">AI 服务</h1>
          <p className="page-subtitle">配置命名的 API 或本机命令行服务，并按任务精细分配模型路由（修改自动保存）</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => onEditService()}>
          <Plus size={14} /> 添加服务
        </button>
      </div>

      <section className="card">
        <div className="row-between" style={{ marginBottom: 12 }}>
          <h3 className="section-heading">已配置服务</h3>
          <span className={`pill ${agyAvailable ? 'pill-ok' : 'pill-muted'}`}>
            Antigravity CLI {agyAvailable ? '已就绪' : '未检测到'}
          </span>
        </div>

        <div className="stack" style={{ gap: 8 }}>
          {ai.services.map((srv) => {
            const isPrimary = ai.primary === srv.id;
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
                    onChange={() => onSetPrimary(srv.id)}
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
                      {srv.has_key ? ' · 凭据已就绪' : ' · 未配置密钥'}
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
                      onClick={() => onDeleteService(srv.id)}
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
              <th>说明</th>
              <th style={{ width: 240 }}>使用服务</th>
            </tr>
          </thead>
          <tbody>
            {TASK_LABELS.map((task) => (
              <tr key={task.key}>
                <td style={{ fontWeight: 600 }}>{task.label}</td>
                <td style={{ color: 'var(--text-muted)' }}>{task.desc}</td>
                <td>
                  <select
                    className="select"
                    value={ai.routes[task.key] || ''}
                    onChange={(e) => onSetRoute(task.key, e.target.value)}
                  >
                    <option value="">跟随默认服务</option>
                    {ai.services.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} ({s.model})
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
