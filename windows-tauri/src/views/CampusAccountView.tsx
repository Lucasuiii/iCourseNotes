import { useState } from 'react';
import { KeyRound, ShieldCheck } from 'lucide-react';
import type { SettingsSnapshot } from '../lib/types';

interface CampusAccountViewProps {
  settings: SettingsSnapshot;
  onSaveCampus: (payload: Record<string, unknown>) => Promise<void> | void;
  onOpenEnrollment: (stuid: string) => void;
}

export function CampusAccountView({ settings, onSaveCampus, onOpenEnrollment }: CampusAccountViewProps) {
  const [stuid, setStuid] = useState('');
  const [password, setPassword] = useState('');
  const [otpSecret, setOtpSecret] = useState('');
  const [saving, setSaving] = useState(false);
  const configured = new Set(settings.configured);
  const dirty = Boolean(stuid.trim() || password.trim() || otpSecret.trim());

  const handleSave = async () => {
    if (saving) return;
    const payload: Record<string, unknown> = {};
    if (stuid.trim()) payload.STUID = stuid.trim();
    if (password.trim()) payload.UISPSW = password.trim();
    if (otpSecret.trim()) payload.UIS_OTP_SECRET = otpSecret.trim();
    setSaving(true);
    try {
      await onSaveCampus(payload);
      setStuid('');
      setPassword('');
      setOtpSecret('');
    } finally {
      setSaving(false);
    }
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">校园账号</h1>
          <p className="page-subtitle">用于抓取课程回放与课表，仅在本机工作进程内使用，不上传至任何第三方</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => onOpenEnrollment(stuid)}>
          <KeyRound size={14} /> 绑定校园动态口令
        </button>
      </div>

      <section className="card stack" style={{ gap: 14 }}>
        <div className="row" style={{ gap: 8 }}>
          <span className={`pill ${configured.has('STUID') && configured.has('UISPSW') ? 'pill-ok' : 'pill-warn'}`}>
            <ShieldCheck size={12} /> 统一身份认证 {configured.has('STUID') && configured.has('UISPSW') ? '已保存' : '待配置'}
          </span>
          <span className={`pill ${configured.has('UIS_OTP_SECRET') ? 'pill-ok' : 'pill-muted'}`}>
            动态口令 {configured.has('UIS_OTP_SECRET') ? '已绑定' : '可选'}
          </span>
        </div>

        <div className="form-grid">
          <div className="field">
            <span className="field-label">学号（STUID）</span>
            <input className="input mono" value={stuid} onChange={(e) => setStuid(e.target.value)} placeholder="留空保持不变" />
          </div>
          <div className="field">
            <span className="field-label">密码（UISPSW）</span>
            <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="留空保持不变" />
          </div>
        </div>

        <div className="field">
          <span className="field-label">动态口令 Base32 密钥（UIS_OTP_SECRET，可选）</span>
          <input className="input mono" type="password" value={otpSecret} onChange={(e) => setOtpSecret(e.target.value)} placeholder="推荐使用右上角向导自动绑定" />
        </div>

        {dirty && (
          <div className="scoped-save-bar">
            <span style={{ fontSize: 12.5 }}>校园账号凭据有未保存更改</span>
            <div className="row">
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setStuid('');
                  setPassword('');
                  setOtpSecret('');
                }}
              >
                还原
              </button>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={saving}
                onClick={() => void handleSave()}
              >
                {saving ? '保存中…' : '保存校园凭据'}
              </button>
            </div>
          </div>
        )}
      </section>
    </>
  );
}
