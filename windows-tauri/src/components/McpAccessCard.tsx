import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  FileText,
  Image as ImageIcon,
  List,
  MessageSquareText,
  Puzzle,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
} from 'lucide-react';
import type { McpAgentStatus, McpStatusInfo } from '../lib/types';

interface McpAccessCardProps {
  status: McpStatusInfo | null;
  busy: boolean;
  onRefresh: () => void;
  onInstall: (agentId?: string, label?: string) => void;
  onUninstall: (agentId?: string, label?: string) => void;
}

const MCP_TOOLS = [
  { id: 'list_notes', icon: List, summary: '课程、学期与讲次目录' },
  { id: 'search_notes', icon: Search, summary: '关键字与课程范围检索' },
  { id: 'read_note', icon: FileText, summary: 'Markdown 正文与图注索引' },
  { id: 'list_annotations', icon: MessageSquareText, summary: '个人重点标记与复习清单' },
  { id: 'get_note_figure', icon: ImageIcon, summary: '按需读取单张板书图片' },
];

function headlineFor(status: McpStatusInfo | null): string {
  if (!status) return '正在检测本机 AI Agent…';
  if (status.detected_count === 0) return '未检测到已安装的 AI Agent';
  if (status.up_to_date) return `已接入 ${status.connected_count} 个本机 Agent`;
  if (status.connected_count > 0) {
    return `已接入 ${status.connected_count}/${status.detected_count} 个本机 Agent`;
  }
  return `检测到 ${status.detected_count} 个可接入的本机 Agent`;
}

export function McpAccessCard({
  status,
  busy,
  onRefresh,
  onInstall,
  onUninstall,
}: McpAccessCardProps) {
  const [showDetails, setShowDetails] = useState(false);
  const [snippetMode, setSnippetMode] = useState<'json' | 'toml'>('json');
  const [copiedLabel, setCopiedLabel] = useState('');

  const agents = status?.agents || [];
  const detectedAgents = agents.filter((a) => a.detected || a.configured);
  const displayAgents: McpAgentStatus[] = detectedAgents.length > 0 ? detectedAgents : agents.slice(0, 1);
  const allConnected = Boolean(status && status.detected_count > 0 && status.up_to_date);
  const runtimeReady = Boolean(status && status.server_available && status.python_available);

  const copySnippet = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedLabel(label);
      window.setTimeout(() => setCopiedLabel(''), 1800);
    } catch {
      setCopiedLabel('复制失败');
      window.setTimeout(() => setCopiedLabel(''), 1800);
    }
  };

  return (
    <section className="card stack" style={{ gap: 12 }}>
      <div className="row-between" style={{ gap: 12 }}>
        <div className="row" style={{ gap: 10, minWidth: 0 }}>
          {allConnected ? (
            <ShieldCheck size={17} style={{ color: 'var(--accent)', flexShrink: 0 }} />
          ) : (
            <Puzzle size={17} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
          )}
          <div style={{ minWidth: 0 }}>
            <div className="row" style={{ gap: 8 }}>
              <h3 className="section-heading">Agent 只读访问（MCP）</h3>
              {status && (
                <span className="pill pill-muted tabular">{status.notes_count} 堂笔记 · 只读按需读图</span>
              )}
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
              {headlineFor(status)}。提供课程目录、全文检索、批注查询与单张板书图按需加载，不写明文、不含审核与推送权限。
            </div>
          </div>
        </div>

        <div className="row" style={{ flexShrink: 0 }}>
          <button
            type="button"
            className="btn btn-sm"
            disabled={busy}
            title="重新扫描本机已安装的 AI Agent"
            onClick={onRefresh}
          >
            <RefreshCw size={13} />
          </button>
          {!allConnected ? (
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={busy || !runtimeReady}
              onClick={() => onInstall()}
            >
              {(status?.connected_count || 0) > 0 ? '一键补全' : '一键接入全部'}
            </button>
          ) : (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              disabled={busy}
              onClick={() => onUninstall()}
            >
              <Trash2 size={13} /> 移除全部
            </button>
          )}
        </div>
      </div>

      {status && (!status.server_available || !status.python_available) && (
        <div className="pill pill-accent" style={{ width: 'fit-content' }}>
          MCP 运行文件缺失（{status.server_available ? '缺少 Python 环境' : '缺少 mcp_server.py'}）
        </div>
      )}

      {displayAgents.length > 0 && (
        <div className="stack" style={{ gap: 8 }}>
          {displayAgents.map((agent) => (
            <div key={agent.id} className="card-subtle row-between" style={{ gap: 12 }}>
              <div style={{ minWidth: 0 }}>
                <div className="row" style={{ gap: 8 }}>
                  <span style={{ fontWeight: 600, fontSize: 13 }}>{agent.name}</span>
                  {agent.config_error ? (
                    <span className="pill pill-accent">配置异常：{agent.config_error}</span>
                  ) : agent.up_to_date ? (
                    <span className="pill pill-ok"><CheckCircle2 size={11} /> 已接入</span>
                  ) : agent.configured ? (
                    <span className="pill pill-accent">需更新路径</span>
                  ) : (
                    <span className="pill pill-muted">{agent.detected ? '未接入' : '未检测到'}</span>
                  )}
                </div>
                <div className="mono" style={{ fontSize: 11, color: 'var(--text-faint)', marginTop: 2 }}>
                  {agent.short_path}
                </div>
              </div>

              <div className="row" style={{ flexShrink: 0 }}>
                {!agent.up_to_date && (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busy || !runtimeReady}
                    onClick={() => onInstall(agent.id, agent.name)}
                  >
                    {agent.configured ? '更新' : '接入'}
                  </button>
                )}
                {agent.configured && (
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    disabled={busy}
                    onClick={() => onUninstall(agent.id, agent.name)}
                  >
                    移除
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {status && (
        <div style={{ borderTop: '1px solid var(--border)', paddingTop: 10 }}>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => setShowDetails((v) => !v)}
            style={{ paddingLeft: 0 }}
          >
            {showDetails ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            工具列表与手动配置片段
          </button>

          {showDetails && (
            <div className="stack" style={{ gap: 10, marginTop: 10 }}>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))',
                  gap: 8,
                }}
              >
                {MCP_TOOLS.map((tool) => {
                  const Icon = tool.icon;
                  return (
                    <div key={tool.id} className="card-subtle row" style={{ gap: 8, padding: '8px 10px' }}>
                      <Icon size={13} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
                      <div style={{ minWidth: 0 }}>
                        <div className="mono" style={{ fontSize: 11.5, fontWeight: 600 }}>{tool.id}</div>
                        <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>{tool.summary}</div>
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="row-between" style={{ gap: 8 }}>
                <div className="segmented-control">
                  <button
                    type="button"
                    className={`segmented-item ${snippetMode === 'json' ? 'active' : ''}`}
                    onClick={() => setSnippetMode('json')}
                  >
                    JSON（Claude / Antigravity / Cursor）
                  </button>
                  <button
                    type="button"
                    className={`segmented-item ${snippetMode === 'toml' ? 'active' : ''}`}
                    onClick={() => setSnippetMode('toml')}
                  >
                    TOML（Codex）
                  </button>
                </div>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() =>
                    void copySnippet(
                      snippetMode === 'toml' ? status.snippet_toml : status.snippet_json,
                      snippetMode === 'toml' ? '已复制 TOML' : '已复制 JSON'
                    )
                  }
                >
                  <Copy size={12} /> {copiedLabel || '复制'}
                </button>
              </div>

              <pre
                className="card-subtle mono"
                style={{
                  fontSize: 11,
                  lineHeight: 1.45,
                  margin: 0,
                  overflowX: 'auto',
                  whiteSpace: 'pre',
                }}
              >
                {snippetMode === 'toml' ? status.snippet_toml : status.snippet_json}
              </pre>
              <div className="mono" style={{ fontSize: 11, color: 'var(--text-faint)' }}>
                MCP Server：{status.server_path}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
