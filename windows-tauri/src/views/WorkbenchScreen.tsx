import { useEffect, useRef } from 'react';
import {
  Activity,
  BookOpen,
  Cpu,
  FolderOpen,
  GraduationCap,
  Info,
  RefreshCw,
  Settings,
  Sparkles,
  TextQuote,
  UserCircle2,
} from 'lucide-react';
import { type RecognitionMonitor, useReadyCount } from '../lib/recognitionMonitor';
import type { GithubProfile, WorkbenchTab } from '../lib/types';

function ReadyNavBadge({ monitor }: { monitor: RecognitionMonitor }) {
  const readyCount = useReadyCount(monitor);
  return readyCount > 0 ? <span className="wb-nav-badge">{readyCount}</span> : null;
}

interface WorkbenchScreenProps {
  activeTab: WorkbenchTab;
  onSelectTab: (tab: WorkbenchTab) => void;
  monitor: RecognitionMonitor;
  unpushedCount: number;
  profile: GithubProfile | null;
  workspaceMode?: 'personal' | 'project';
  children: React.ReactNode;
}

export function WorkbenchScreen({
  activeTab,
  onSelectTab,
  monitor,
  unpushedCount,
  profile,
  workspaceMode,
  children,
}: WorkbenchScreenProps) {
  const scrollRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [activeTab]);

  const groups: Array<{
    title: string;
    primary?: boolean;
    items: Array<{ key: WorkbenchTab; label: string; icon: typeof Activity; badge?: number }>;
  }> = [
    {
      title: '工作台',
      primary: true,
      items: [
        { key: 'recognize', label: '识别', icon: Activity },
        { key: 'sync', label: '同步', icon: RefreshCw, badge: unpushedCount || undefined },
        { key: 'materials', label: '课程资料', icon: FolderOpen },
      ],
    },
    {
      title: '配置',
      items: [
        { key: 'ai', label: 'AI 服务', icon: Sparkles },
        { key: 'courses', label: '课程订阅', icon: BookOpen },
        { key: 'prompts', label: '摘要风格', icon: TextQuote },
      ],
    },
    {
      title: '设置',
      items: [
        { key: 'workspace', label: '账号与工作区', icon: UserCircle2 },
        { key: 'campus', label: '校园账号', icon: GraduationCap },
        { key: 'environment', label: '本地识别与诊断', icon: Cpu },
        { key: 'about', label: '版本与功能', icon: Info },
      ],
    },
  ];

  return (
    <div className="notes-layout">
      <aside className="wb-sidebar" aria-label="工作台导航">
        <div className="wb-sidebar-scroll">
          {groups.map((group) => (
            <div key={group.title} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              <div className={`wb-group-title ${group.primary ? 'primary' : ''}`}>{group.title}</div>
              {group.items.map((item) => {
                const Icon = item.icon;
                return (
                  <button
                    key={item.key}
                    type="button"
                    className={`wb-nav-item ${activeTab === item.key ? 'active' : ''}`}
                    onClick={() => onSelectTab(item.key)}
                  >
                    <Icon size={15} />
                    <span>{item.label}</span>
                    {item.key === 'recognize' ? (
                      <ReadyNavBadge monitor={monitor} />
                    ) : item.badge ? (
                      <span className="wb-nav-badge">{item.badge}</span>
                    ) : null}
                  </button>
                );
              })}
            </div>
          ))}
        </div>

        <button type="button" className="account-footer" onClick={() => onSelectTab('workspace')}>
          <div className="avatar-circle">
            {profile?.avatar_data_url ? (
              <img src={profile.avatar_data_url} alt={profile.name} />
            ) : (
              (profile?.name || 'I').slice(0, 1).toUpperCase()
            )}
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ fontSize: 12.5, fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {profile?.name || (workspaceMode === 'personal' ? '个人工作区' : '项目工作区')}
            </div>
            <div style={{ fontSize: 11, color: 'var(--text-faint)' }}>
              {profile?.login ? `@${profile.login}` : '本机 DPAPI 保护'}
            </div>
          </div>
          <Settings size={14} style={{ color: 'var(--text-muted)' }} />
        </button>
      </aside>

      <main className="page-scroll" ref={scrollRef}>
        <div className="page-inner">{children}</div>
      </main>
    </div>
  );
}
