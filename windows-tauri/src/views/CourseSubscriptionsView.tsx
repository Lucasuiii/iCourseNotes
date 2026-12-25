import { useEffect, useState } from 'react';
import { Cloud, ListFilter } from 'lucide-react';
import type { SettingsSnapshot } from '../lib/types';

interface CourseSubscriptionsViewProps {
  settings: SettingsSnapshot;
  onSaveLocal: (mode: 'follow' | 'custom', ids: string) => void;
  onSaveCloud: (ids: string) => void;
  onOpenCoursePicker: (target: 'local' | 'cloud') => void;
}

export function CourseSubscriptionsView({
  settings,
  onSaveLocal,
  onSaveCloud,
  onOpenCoursePicker,
}: CourseSubscriptionsViewProps) {
  const isPersonal = settings.workspace_mode === 'personal';
  const [mode, setMode] = useState<'follow' | 'custom'>(isPersonal ? 'custom' : settings.local_course_mode);
  const [localIds, setLocalIds] = useState(settings.course_ids);
  const [cloudIds, setCloudIds] = useState(settings.cloud_courses);

  useEffect(() => {
    setMode(isPersonal ? 'custom' : settings.local_course_mode);
    setLocalIds(settings.course_ids);
    setCloudIds(settings.cloud_courses);
  }, [isPersonal, settings.local_course_mode, settings.course_ids, settings.cloud_courses]);

  const localDirty = (!isPersonal && mode !== settings.local_course_mode) || localIds !== settings.course_ids;
  const cloudDirty = cloudIds !== settings.cloud_courses;

  return (
    <>
      <div className="page-header">
        <div>
          <h1 className="page-title">课程订阅</h1>
          <p className="page-subtitle">
            {isPersonal
              ? '个人工作区仅支持本地识别。切换至项目工作区可设置云端课程。'
              : '分别管理本机识别订阅与 GitHub Actions 云端定时订阅，独立保存互不干扰'}
          </p>
        </div>
      </div>

      <section className="card stack" style={{ gap: 14 }}>
        <div className="row-between">
          <div>
            <h3 className="section-heading">本机订阅范围</h3>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              决定点击「检查新回放」时默认扫描的课程
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={() => onOpenCoursePicker('local')}>
            <ListFilter size={13} /> 从课表勾选…
          </button>
        </div>

        {!isPersonal && (
          <div className="segmented-control" style={{ width: 'fit-content' }}>
            <button type="button" className={`segmented-item ${mode === 'follow' ? 'active' : ''}`} onClick={() => setMode('follow')}>
              沿用云端订阅
            </button>
            <button type="button" className={`segmented-item ${mode === 'custom' ? 'active' : ''}`} onClick={() => setMode('custom')}>
              自定义本机列表
            </button>
          </div>
        )}

        {(isPersonal || mode === 'custom') && (
          <div className="field">
            <span className="field-label">课程 ID（英文逗号分隔）</span>
            <input className="input mono" value={localIds} onChange={(e) => setLocalIds(e.target.value)} placeholder="101,102,103" />
          </div>
        )}

        {localDirty && (
          <div className="scoped-save-bar">
            <span style={{ fontSize: 12.5 }}>本机订阅有未保存修改</span>
            <div className="row">
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setMode(settings.local_course_mode);
                  setLocalIds(settings.course_ids);
                }}
              >
                还原
              </button>
              <button type="button" className="btn btn-sm btn-primary" onClick={() => onSaveLocal(mode, localIds)}>
                保存本机订阅
              </button>
            </div>
          </div>
        )}
      </section>

      {!isPersonal ? (
        <section className="card stack" style={{ gap: 14 }}>
          <div className="row-between">
            <div>
              <div className="row" style={{ gap: 7 }}>
                <Cloud size={15} style={{ color: 'var(--accent)' }} />
                <h3 className="section-heading">云端定时订阅</h3>
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                同步更新仓库 <span className="mono">{settings.repository}</span> 的 Actions Secret <code className="mono">COURSE_IDS</code>
              </div>
            </div>
            <button type="button" className="btn btn-sm" onClick={() => onOpenCoursePicker('cloud')}>
              <ListFilter size={13} /> 选择云端课程…
            </button>
          </div>

          <div className="field">
            <span className="field-label">云端 COURSE_IDS</span>
            <input className="input mono" value={cloudIds} onChange={(e) => setCloudIds(e.target.value)} placeholder="101,102,103" />
          </div>

          {cloudDirty && (
            <div className="scoped-save-bar">
              <span style={{ fontSize: 12.5 }}>将覆盖 GitHub Actions 仓库密钥 COURSE_IDS</span>
              <div className="row">
                <button type="button" className="btn btn-sm" onClick={() => setCloudIds(settings.cloud_courses)}>
                  放弃
                </button>
                <button type="button" className="btn btn-sm btn-primary" onClick={() => onSaveCloud(cloudIds)}>
                  保存并同步到云端
                </button>
              </div>
            </div>
          )}
        </section>
      ) : (
        <section className="card-subtle" style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
          个人工作区仅支持本地识别。切换至项目工作区可设置云端课程。
        </section>
      )}
    </>
  );
}
