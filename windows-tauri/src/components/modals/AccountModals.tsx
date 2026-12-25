import { useState } from 'react';
import { CheckCircle2, FileText } from 'lucide-react';
import {
  buildServicePayload,
  DEEPSEEK_BASE_URL,
  defaultBaseForKind,
  DEFAULT_MAX_TOKENS,
  EFFORT_OPTIONS_BY_KIND,
  isLocalAiKind,
  MAX_MAX_TOKENS,
  MIN_MAX_TOKENS,
  nextBaseForKindSwitch,
  normalizeEffortForKind,
  parseMaxTokens,
  requiresNewApiKey,
  SERVICE_KIND_OPTIONS,
} from '../../lib/aiContract';
import { errorMessage, rpc } from '../../lib/ipc';
import type { AIServiceKind, AIServiceProfile, LocalCliAgentStatus, ModelCatalogItem } from '../../lib/types';
import { ModalShell } from './ModalShell';

export function ServiceEditorModal({
  initial,
  presetKind,
  presetName,
  localCliAgents,
  onClose,
  onSave,
}: {
  initial?: AIServiceProfile;
  presetKind?: AIServiceKind;
  presetName?: string;
  localCliAgents?: Partial<Record<'antigravity' | 'claude' | 'codex', LocalCliAgentStatus>>;
  onClose: () => void;
  onSave: (service: AIServiceProfile) => Promise<void>;
}) {
  const initialKind: AIServiceKind = initial?.kind || presetKind || 'openai';
  const [name, setName] = useState(initial?.name || presetName || '');
  const [kind, setKind] = useState<AIServiceKind>(initialKind);
  const [base, setBase] = useState(() =>
    isLocalAiKind(initialKind)
      ? ''
      : initialKind === 'deepseek'
      ? DEEPSEEK_BASE_URL
      : initial?.base || defaultBaseForKind(initialKind)
  );
  const [model, setModel] = useState(
    initial?.model || (initialKind === 'antigravity' ? 'gemini-4-neon-medium' : '')
  );
  const [effort, setEffort] = useState<string>(() => normalizeEffortForKind(initialKind, initial?.effort) || '');
  const [maxTokens, setMaxTokens] = useState(String(initial?.maxTokens ?? DEFAULT_MAX_TOKENS));
  const [key, setKey] = useState('');
  const [models, setModels] = useState<ModelCatalogItem[]>([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [modelError, setModelError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');

  const isLocal = isLocalAiKind(kind);
  const isDeepSeek = kind === 'deepseek';
  const effortOptions = EFFORT_OPTIONS_BY_KIND[kind];
  const parsedTokens = parseMaxTokens(maxTokens);
  const baseRequired = !isLocal;
  const needsNewKey = requiresNewApiKey({ kind, base }, initial);

  const handleKindChange = (nextKind: AIServiceKind) => {
    setKind(nextKind);
    setKey('');
    setModels([]);
    setModelError('');
    setSaveError('');
    setEffort(normalizeEffortForKind(nextKind, effort) || '');
    setBase(nextBaseForKindSwitch(base, nextKind));
  };

  const fetchModels = async () => {
    setLoadingModels(true);
    setModelError('');
    if (needsNewKey && !key.trim()) {
      setModelError('切换协议或修改接口地址后，请先填写对应的 API 密钥再获取模型。');
      setLoadingModels(false);
      return;
    }
    const effectiveTokens = parsedTokens ?? DEFAULT_MAX_TOKENS;
    const draft = buildServicePayload(
      {
        id: initial?.id || 'draft',
        name: name.trim() || 'draft',
        kind,
        base,
        model: model.trim() || 'default',
        effort: effort || null,
        maxTokens: effectiveTokens,
        key,
      },
      initial
    );
    try {
      const list = await rpc.call<ModelCatalogItem[]>('ai.list_models', { service: draft });
      const normalized = Array.isArray(list) ? list : [];
      setModels(normalized);
      if (!model.trim() && normalized.length > 0) {
        setModel(normalized[0].id);
      }
      if (normalized.length === 0) {
        setModelError('未返回可用模型，请手动输入模型 ID。');
      }
    } catch (err) {
      setModelError(errorMessage(err));
    } finally {
      setLoadingModels(false);
    }
  };

  const handleSave = async () => {
    setSaveError('');
    if (!name.trim() || !model.trim() || (baseRequired && !base.trim())) {
      setSaveError('请填写名称、基础地址和模型 ID。');
      return;
    }
    if (parsedTokens === null) {
      setSaveError(`最大输出 Token 必须为 ${MIN_MAX_TOKENS}–${MAX_MAX_TOKENS} 之间的整数。`);
      return;
    }
    const payload = buildServicePayload(
      {
        id: initial?.id || `srv-${Date.now()}`,
        name,
        kind,
        base,
        model,
        effort: effort || null,
        maxTokens: parsedTokens,
        key,
      },
      initial
    );
    setSaving(true);
    try {
      await onSave(payload);
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <ModalShell
      title={initial ? '编辑 AI 服务' : '添加 AI 服务'}
      onClose={() => {
        if (!saving) onClose();
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={saving} onClick={onClose}>
            取消
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={saving || !name.trim() || !model.trim() || (baseRequired && !base.trim())}
            onClick={() => void handleSave()}
          >
            {saving ? '保存中…' : '保存服务'}
          </button>
        </>
      }
    >
      {saveError && (
        <div
          role="alert"
          style={{
            padding: '8px 10px',
            borderRadius: 8,
            background: 'var(--status-danger-soft)',
            color: 'var(--status-danger)',
            fontSize: 12.5,
          }}
        >
          {saveError}
        </div>
      )}

      <div className="form-grid">
        <div className="field">
          <span className="field-label">显示名称</span>
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：DeepSeek 备用" />
        </div>
        <div className="field">
          <span className="field-label">协议 / 类型</span>
          <select className="select" value={kind} onChange={(e) => handleKindChange(e.target.value as AIServiceKind)}>
            {SERVICE_KIND_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {isLocal &&
        (kind === 'antigravity' || kind === 'claude' || kind === 'codex') &&
        localCliAgents?.[kind]?.available === false && (
          <div
            className="card-subtle"
            style={{ fontSize: 12, color: 'var(--status-warn)', padding: '8px 10px' }}
          >
            当前未在 PATH 或 <code>~/.local/bin</code> 检测到 <code>{kind === 'antigravity' ? 'agy' : kind}</code> 可执行文件；仍可先行保存配置，安装并登录后即可使用。
          </div>
        )}

      {!isLocal && (
        <div className="field">
          <span className="field-label">接口地址 (Base URL)</span>
          <input
            className="input mono"
            value={base}
            readOnly={isDeepSeek}
            onChange={(e) => setBase(e.target.value)}
            placeholder="https://api.example.com/v1"
          />
          {isDeepSeek && <span className="field-hint">DeepSeek 官方端点固定为 {DEEPSEEK_BASE_URL}</span>}
        </div>
      )}

      <div className="form-grid">
        <div className="field">
          <span className="field-label">模型名称</span>
          <div className="row" style={{ gap: 6 }}>
            <input
              className="input mono"
              list="ics-fetched-models"
              value={model}
              onChange={(e) => setModel(e.target.value)}
              placeholder="输入模型 ID 或获取列表"
            />
            <button type="button" className="btn btn-sm" disabled={loadingModels || saving} onClick={() => void fetchModels()}>
              {loadingModels ? '获取中…' : '获取模型'}
            </button>
          </div>
          {models.length > 0 && (
            <datalist id="ics-fetched-models">
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label !== m.id ? m.label : ''}
                </option>
              ))}
            </datalist>
          )}
          {modelError && <span style={{ fontSize: 11.5, color: 'var(--status-danger)' }}>{modelError}</span>}
        </div>

        {effortOptions.length > 0 && (
          <div className="field">
            <span className="field-label">推理强度</span>
            <select className="select" value={effort} onChange={(e) => setEffort(e.target.value)}>
              <option value="">沿用任务默认</option>
              {effortOptions.map((level) => (
                <option key={level} value={level}>
                  {level}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {!isLocal && (
        <div className="form-grid">
          <div className="field">
            <span className="field-label">API 密钥</span>
            <input
              className="input"
              type="password"
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder={
                needsNewKey
                  ? initial?.has_key
                    ? '已更换协议或地址，请重新填写该服务的 API 密钥'
                    : 'sk-...'
                  : '留空沿用原密钥，更换地址或协议需重填'
              }
            />
          </div>
          <div className="field">
            <span className="field-label">最大输出 Token</span>
            <input
              className="input tabular"
              type="number"
              min={MIN_MAX_TOKENS}
              max={MAX_MAX_TOKENS}
              value={maxTokens}
              onChange={(e) => setMaxTokens(e.target.value)}
            />
            <span style={{ fontSize: 11, color: 'var(--text-faint)' }}>
              含推理模型思考 token，长课建议 16384–32768
            </span>
          </div>
        </div>
      )}
    </ModalShell>
  );
}

export function EnrollmentModal({
  stuid,
  onClose,
  onComplete,
}: {
  stuid: string;
  onClose: () => void;
  onComplete: () => Promise<void> | void;
}) {
  const [stage, setStage] = useState<'login' | 'captcha' | 'puzzle' | 'mobile' | 'sms' | 'done'>('login');
  const [student, setStudent] = useState(stuid);
  const [password, setPassword] = useState('');
  const [captchaImage, setCaptchaImage] = useState('');
  const [captchaCode, setCaptchaCode] = useState('');
  const [puzzleImage, setPuzzleImage] = useState('');
  const [puzzlePiece, setPuzzlePiece] = useState('');
  const [puzzleX, setPuzzleX] = useState(120);
  const [phoneTail, setPhoneTail] = useState('');
  const [smsCode, setSmsCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const handleClose = () => {
    if (busy) return;
    void rpc.call('enrollment.cancel').catch(() => {});
    onClose();
  };

  const applyStepResult = async (res: Record<string, unknown>) => {
    const next = String(res.stage || '');
    if (next === 'captcha') {
      setCaptchaImage(String(res.image || ''));
      setStage('captcha');
    } else if (next === 'puzzle') {
      setPuzzleImage(String(res.image || ''));
      setPuzzlePiece(String(res.piece || ''));
      if (res.message) setError(String(res.message));
      setStage('puzzle');
    } else if (next === 'mobile') {
      setPhoneTail(String(res.phone || ''));
      setStage('mobile');
    } else if (next === 'sms') {
      setStage('sms');
    } else if (next === 'done' || res.bound) {
      setStage('done');
      await onComplete();
    } else {
      setError('绑定状态异常，请重新开始。');
    }
  };

  const submitLogin = async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await rpc.call<Record<string, unknown>>('enrollment.start', {
        stuid: student.trim(),
        password,
      });
      setPassword('');
      await applyStepResult(res);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const submitStep = async (action: string, value: unknown = '') => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await rpc.call<Record<string, unknown>>('enrollment.step', { action, value });
      await applyStepResult(res);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="校园动态口令绑定"
      onClose={handleClose}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={handleClose}>
            关闭
          </button>
          {stage === 'login' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !student.trim() || !password}
              onClick={() => void submitLogin()}
            >
              {busy ? '登录中…' : '登录并检查'}
            </button>
          )}
          {stage === 'captcha' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !captchaCode.trim()}
              onClick={() => void submitStep('captcha', captchaCode.trim())}
            >
              {busy ? '提交中…' : '提交验证码'}
            </button>
          )}
          {stage === 'puzzle' && (
            <>
              <button type="button" className="btn" disabled={busy} onClick={() => void submitStep('refresh')}>
                换一张
              </button>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submitStep('solve', puzzleX)}>
                {busy ? '校验中…' : `确认拼图位置 (${puzzleX}px)`}
              </button>
            </>
          )}
          {stage === 'mobile' && (
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submitStep('send')}>
              {busy ? '发送中…' : '发送短信验证码'}
            </button>
          )}
          {stage === 'sms' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || smsCode.trim().length < 4}
              onClick={() => void submitStep('bind', smsCode.trim())}
            >
              {busy ? '绑定中…' : '完成绑定'}
            </button>
          )}
        </>
      }
    >
      {error && (
        <div
          role="alert"
          style={{
            padding: '8px 10px',
            borderRadius: 8,
            background: 'var(--status-danger-soft)',
            color: 'var(--status-danger)',
            fontSize: 12.5,
          }}
        >
          {error}
        </div>
      )}

      {stage === 'login' && (
        <div className="stack" style={{ gap: 10 }}>
          <div className="field">
            <span className="field-label">学号</span>
            <input className="input mono" value={student} onChange={(e) => setStudent(e.target.value)} placeholder="请输入学号" />
          </div>
          <div className="field">
            <span className="field-label">统一身份认证密码</span>
            <input
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="仅在本机绑定流程中使用"
            />
          </div>
          <span className="field-hint">密钥绑定后直接由 Python 后端加密写入 DPAPI，不会明文返回给界面。</span>
        </div>
      )}

      {stage === 'captcha' && (
        <div className="stack" style={{ gap: 10 }}>
          {captchaImage && (
            <img
              src={`data:image/png;base64,${captchaImage}`}
              alt="图形验证码"
              style={{ maxHeight: 56, borderRadius: 6, width: 'fit-content' }}
            />
          )}
          <div className="field">
            <span className="field-label">图形验证码</span>
            <input
              className="input mono"
              value={captchaCode}
              onChange={(e) => setCaptchaCode(e.target.value)}
              placeholder="输入图中字符"
            />
          </div>
        </div>
      )}

      {stage === 'puzzle' && (
        <div className="stack" style={{ gap: 10 }}>
          <div
            style={{
              position: 'relative',
              width: 310,
              height: 155,
              borderRadius: 8,
              overflow: 'hidden',
              border: '1px solid var(--border)',
            }}
          >
            {puzzleImage && (
              <img src={`data:image/png;base64,${puzzleImage}`} alt="滑块背景" style={{ width: '100%', height: '100%', display: 'block' }} />
            )}
            {puzzlePiece && (
              <img
                src={`data:image/png;base64,${puzzlePiece}`}
                alt="滑块拼图"
                style={{ position: 'absolute', top: 0, left: `${puzzleX}px`, height: '100%', pointerEvents: 'none' }}
              />
            )}
          </div>
          <input
            type="range"
            min={0}
            max={260}
            value={puzzleX}
            onChange={(e) => setPuzzleX(Number(e.target.value))}
            aria-label="拖动对齐滑块拼图"
          />
          <span className="field-hint">拖动滑块使拼图与缺口对齐，然后点击「确认拼图位置」。</span>
        </div>
      )}

      {stage === 'mobile' && (
        <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
          将向尾号 <span className="mono">{phoneTail || '****'}</span> 的绑定手机发送一次性动态口令绑定短信。
        </div>
      )}

      {stage === 'sms' && (
        <div className="field">
          <span className="field-label">短信验证码</span>
          <input
            className="input mono"
            placeholder="请输入 6 位短信验证码"
            value={smsCode}
            onChange={(e) => setSmsCode(e.target.value)}
          />
        </div>
      )}

      {stage === 'done' && (
        <div className="card-subtle row" style={{ gap: 8, color: 'var(--status-ok)' }}>
          <CheckCircle2 size={16} />
          <span>动态口令已绑定并加密保存至本机。</span>
        </div>
      )}
    </ModalShell>
  );
}

export function OnboardingModal({
  onFinish,
  onGoSettings,
}: {
  onFinish: () => Promise<void> | void;
  onGoSettings: () => Promise<void> | void;
}) {
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void> | void) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      title="欢迎使用 iCourseNotes"
      onClose={() => {
        if (!busy) void run(onFinish);
      }}
      footer={
        <>
          <button type="button" className="btn" disabled={busy} onClick={() => void run(onFinish)}>
            稍后配置
          </button>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void run(onGoSettings)}>
            <FileText size={14} /> 前往配置工作区
          </button>
        </>
      }
    >
      <h2 style={{ fontFamily: 'var(--font-serif)', fontSize: 22, margin: '2px 0 4px' }}>
        课程回放、离线阅读与学术笔记工作台
      </h2>
      <p style={{ margin: 0, color: 'var(--text-secondary)', fontSize: 13.5, lineHeight: 1.65 }}>
        新版 Windows 客户端基于 Tauri 2 构建，延续 macOS 端暖纸阅读美学，并完整复用现有 Python Core、加密数据协议与 CUDA 本地识别能力。
      </p>
      <div className="card-subtle stack" style={{ gap: 8, fontSize: 12.5 }}>
        <div>1. 在「工作台 → 账号与工作区」导入旧项目或填写同步仓库与 DPAPI 密钥</div>
        <div>2. 在「校园账号」与「AI 服务」完成登录和摘要模型路由</div>
        <div>3. 在「本地识别与诊断」确认 CUDA、FFmpeg 与 Qwen3-ASR 模型权重</div>
      </div>
    </ModalShell>
  );
}
