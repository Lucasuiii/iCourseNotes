import { useEffect, useState } from 'react';
import { FolderInput, Mail, Plus, ShieldCheck } from 'lucide-react';
import { native } from '../lib/ipc';
import type { AccountInfo, SettingsSnapshot } from '../lib/types';

interface AccountWorkspaceViewProps {
  settings: SettingsSnapshot;
  accounts: AccountInfo[];
  onSaveWorkspace: (payload: Record<string, unknown>) => void;
  onImportProject: (path: string) => void;
  onCreateAccount: (name: string) => void;
}

export function AccountWorkspaceView({
  settings,
  accounts,
  onSaveWorkspace,
  onImportProject,
  onCreateAccount,
}: AccountWorkspaceViewProps) {
  const [repo, setRepo] = useState(settings.repository);
  const [dbKey, setDbKey] = useState('');
  const [ghToken, setGhToken] = useState('');
  const [smtpSender, setSmtpSender] = useState('');
  const [smtpPass, setSmtpPass] = useState('');
  const [receiverEmail, setReceiverEmail] = useState('');
  const [newAcc, setNewAcc] = useState('');

  useEffect(() => {
    setRepo(settings.repository);
  }, [settings.repository]);

  const dirty =
    repo !== settings.repository ||
    Boolean(dbKey.trim() || ghToken.trim() || smtpSender.trim() || smtpPass.trim() || receiverEmail.trim());

  const save = () => {
    const payload: Record<string, unknown> = { GITHUB_REPOSITORY: repo };
    if (dbKey.trim()) payload.DB_ENCRYPTION_KEY = dbKey.trim();
    if (ghToken.trim()) payload.GH_TOKEN = ghToken.trim();
    if (smtpSender.trim()) payload.SMTP_USER = smtpSender.trim();
    if (smtpPass.trim()) payload.SMTP_PASS = smtpPass.trim();
    if (receiverEmail.trim()) payload.RECEIVER_EMAIL = receiverEmail.trim();
    onSaveWorkspace(payload);
    setDbKey('');
    setGhToken('');
    setSmtpSender('');
    setSmtpPass('');
    setReceiverEmail('');
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">账号与工作区</h1>
          <p className="page-subtitle">所有密钥在 Windows 上通过当前用户 DPAPI 加密保存在 settings.private 中</p>
        </div>
        <button
          type="button"
          className="btn"
          onClick={async () => {
            const dir = await native.pickDirectory('选择已有 iCourseNotes 项目目录');
            if (dir) onImportProject(dir);
          }}
        >
          <FolderInput size={14} /> 导入已有项目…
        </button>
      </div>

      {settings.suggested_project && (
        <div className="scoped-save-bar">
          <div style={{ fontSize: 12.5 }}>
            检测到本机已有项目：<span className="mono">{settings.suggested_project}</span>
          </div>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => onImportProject(settings.suggested_project!)}
          >
            一键导入配置
          </button>
        </div>
      )}

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <h3 className="section-heading">同步仓库与凭据</h3>
          <span className="pill pill-ok"><ShieldCheck size={12} /> DPAPI 本机保护</span>
        </div>

        <div className="form-grid">
          <div className="field">
            <span className="field-label">GitHub 笔记库（owner/repo）</span>
            <input className="input mono" value={repo} onChange={(e) => setRepo(e.target.value)} />
          </div>
          <div className="field">
            <span className="field-label">数据库加密密钥（DB_ENCRYPTION_KEY）</span>
            <input className="input mono" type="password" value={dbKey} onChange={(e) => setDbKey(e.target.value)} placeholder="留空保持已保存密钥" />
          </div>
        </div>

        <div className="field">
          <span className="field-label">GitHub 访问令牌（可选，优先复用系统 gh 登录）</span>
          <input className="input mono" type="password" value={ghToken} onChange={(e) => setGhToken(e.target.value)} placeholder="留空保持不变" />
        </div>

        <div className="row" style={{ gap: 6, marginTop: 6, paddingTop: 12, borderTop: '1px solid var(--border)' }}>
          <Mail size={14} style={{ color: 'var(--text-muted)' }} />
          <span className="field-label">QQ SMTP 推送邮件通知（可选）</span>
        </div>
        <div className="form-grid">
          <div className="field">
            <span className="field-label">发件邮箱（SMTP_USER）</span>
            <input className="input mono" value={smtpSender} onChange={(e) => setSmtpSender(e.target.value)} placeholder="留空保持不变" />
          </div>
          <div className="field">
            <span className="field-label">SMTP 授权码（SMTP_PASS）</span>
            <input className="input" type="password" value={smtpPass} onChange={(e) => setSmtpPass(e.target.value)} placeholder="留空保持不变" />
          </div>
        </div>
        <div className="field">
          <span className="field-label">收件邮箱（RECEIVER_EMAIL）</span>
          <input className="input mono" value={receiverEmail} onChange={(e) => setReceiverEmail(e.target.value)} placeholder="留空保持不变" />
        </div>

        {dirty && (
          <div className="scoped-save-bar">
            <span style={{ fontSize: 12.5 }}>工作区凭据有未保存更改</span>
            <div className="row">
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setRepo(settings.repository);
                  setDbKey('');
                  setGhToken('');
                  setSmtpSender('');
                  setSmtpPass('');
                  setReceiverEmail('');
                }}
              >
                还原
              </button>
              <button type="button" className="btn btn-sm btn-primary" onClick={save}>
                保存工作区配置
              </button>
            </div>
          </div>
        )}
      </section>

      <section className="card stack" style={{ gap: 12 }}>
        <div className="row-between">
          <h3 className="section-heading">本机多账号工作区</h3>
          <span className="field-hint">自动发现旧版 PySide6 LocalAccounts</span>
        </div>
        <div className="stack" style={{ gap: 6 }}>
          {accounts.map((acc) => (
            <div key={acc.id} className="card-subtle row-between">
              <div>
                <div style={{ fontWeight: 600, fontSize: 13 }}>{acc.name}</div>
                <div className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>{acc.path}</div>
              </div>
              <button type="button" className="btn btn-sm" onClick={() => void native.switchWorkspace(acc.path)}>
                在新窗口打开
              </button>
            </div>
          ))}
        </div>
        <div className="row">
          <input className="input" placeholder="新建本机账号显示名称…" value={newAcc} onChange={(e) => setNewAcc(e.target.value)} />
          <button
            type="button"
            className="btn btn-primary"
            disabled={!newAcc.trim()}
            onClick={() => {
              onCreateAccount(newAcc.trim());
              setNewAcc('');
            }}
          >
            <Plus size={14} /> 新建
          </button>
        </div>
      </section>
    </>
  );
}
