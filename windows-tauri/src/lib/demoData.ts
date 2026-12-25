import type {
  AccountInfo,
  AnnotationItem,
  AttentionItem,
  CourseItem,
  GithubProfile,
  HardwareSample,
  MaterialFile,
  McpStatusInfo,
  NotePayload,
  QueueStatus,
  RemoteComparison,
  SettingsSnapshot,
  SummaryPromptsSnapshot,
} from './types';

export const DEMO_PROFILE: GithubProfile = {
  name: 'Lumen',
  login: 'Lucasuiii',
  avatar_data_url: '',
};

export const DEMO_ACCOUNTS: AccountInfo[] = [
  { id: 'default', name: '默认账号', path: 'C:\\Users\\Lumen\\AppData\\Local\\iCourseNotes' },
];

export const DEMO_COURSES: CourseItem[] = [
  { id: '101', title: '数据结构', term: '2026-2027 秋季学期', teacher: '王教授' },
  { id: '102', title: '操作系统', term: '2026-2027 秋季学期', teacher: '李教授' },
  { id: '103', title: '计算机网络', term: '2026-2027 秋季学期', teacher: '张教授' },
  { id: '104', title: '线性代数', term: '2026-2027 秋季学期', teacher: '陈教授' },
  { id: '105', title: '离散数学', term: '2026-2027 秋季学期', teacher: '周教授' },
];

const FLOW_SVG_DATA = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 210" width="680" height="210">
    <rect width="680" height="210" rx="14" fill="#18202c"/>
    <defs>
      <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
        <path d="M0 1 L10 5 L0 9 z" fill="#7fa2d8"/>
      </marker>
    </defs>
    <line x1="120" y1="105" x2="310" y2="55" stroke="#5e87c9" stroke-width="2.5" marker-end="url(#arr)"/>
    <line x1="120" y1="105" x2="310" y2="155" stroke="#5e87c9" stroke-width="2.5" marker-end="url(#arr)"/>
    <line x1="340" y1="68" x2="340" y2="142" stroke="#e8a454" stroke-width="2" stroke-dasharray="5 4"/>
    <line x1="365" y1="55" x2="560" y2="105" stroke="#54b383" stroke-width="2.5" marker-end="url(#arr)"/>
    <line x1="365" y1="155" x2="560" y2="105" stroke="#54b383" stroke-width="2.5" marker-end="url(#arr)"/>
    <circle cx="100" cy="105" r="24" fill="#2f6cb0"/>
    <text x="100" y="110" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="16" font-weight="600">s</text>
    <circle cx="340" cy="52" r="20" fill="#2e3b4e" stroke="#9db2cf" stroke-width="1.5"/>
    <text x="340" y="57" text-anchor="middle" fill="#e6ecf5" font-family="sans-serif" font-size="13">u₁</text>
    <circle cx="340" cy="158" r="20" fill="#2e3b4e" stroke="#9db2cf" stroke-width="1.5"/>
    <text x="340" y="163" text-anchor="middle" fill="#e6ecf5" font-family="sans-serif" font-size="13">u₂</text>
    <circle cx="580" cy="105" r="24" fill="#2d8a5b"/>
    <text x="580" y="110" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="16" font-weight="600">t</text>
    <text x="200" y="66" fill="#9fc2f5" font-family="monospace" font-size="13">5 / 10</text>
    <text x="195" y="152" fill="#9fc2f5" font-family="monospace" font-size="13">10 / 12</text>
    <text x="352" y="109" fill="#f0c178" font-family="sans-serif" font-size="12">残差退流 δ</text>
    <text x="455" y="66" fill="#8ce0b3" font-family="monospace" font-size="13">10 / 10</text>
    <text x="455" y="152" fill="#8ce0b3" font-family="monospace" font-size="13">15 / 16</text>
  </svg>`
)}`;

export const DEMO_NOTES: NotePayload[] = [
  {
    id: 'local-ds-08',
    source: 'local',
    status: 'awaiting_review',
    publishable: true,
    can_reprocess: true,
    approved: false,
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 08 讲 图与网络流',
    lecture_date: '2026-12-22',
    sub_id: 'sub-ds-08',
    version: 'sha256:9f2a41c8',
    summary_model: 'Qwen3-ASR-1.7B + DeepSeek Reasoner',
    has_transcript: true,
    summary: `> **课务与作业提醒**：本周作业（第 6 章习题 6.12、6.15）已对照板书与口述核对，截止时间下周三 23:59。

## 一、流网络与最小割问题

1. **流网络与 s–t 割的定义**：设网络 $G = (V, E, s, t, c)$，其中源点 $s$ 与汇点 $t$ 为边界节点，每条边容量 $c(e) > 0$。将顶点集 $V$ 划分为不相交子集 $(A, B)$ 满足 $s \\in A,\\; t \\in B$，割容量只计入从 $A$ 流向 $B$ 的边：

$$\\operatorname{cap}(A, B) = \\sum_{e\\;\\text{out of}\\;A} c(e), \\qquad \\sum_{e\\;\\text{into}\\;v} f(e) = \\sum_{e\\;\\text{out of}\\;v} f(e)$$

2. **最大流线性规划视角**：由于除 $s, t$ 外所有节点满足流守恒约束，加入容量上下界 $0 \\le f(e) \\le c(e)$ 后，最大流自然构成一个线性规划问题。

![课堂原图 · 00:17:59：最大流问题定义——容量约束、流守恒与示例网络 val(f) = 25](${FLOW_SVG_DATA})

## 二、贪心算法的局限与残差网络 $G_f$

朴素贪心无法撤销早期做出的局部最优选择；构造同时包含正向边 $c_f(u, v) = c(e) - f(e)$ 与反向边 $c_f(v, u) = f(e)$ 的残差网络 $G_f$ 后，每轮沿增广路径调整瓶颈容量 $\\delta$，使总流量 $\\operatorname{val}(f') = \\operatorname{val}(f) + \\delta$ 严格递增。

## 三、最大流最小割定理

以下三个命题等价：

- $f$ 是网络 $G$ 中的最大流；
- 残差网络 $G_f$ 中不存在从 $s$ 到 $t$ 的增广路径；
- 存在某个 s–t 割 $(A, B)$ 使得 $\\operatorname{val}(f) = \\operatorname{cap}(A, B)$。

> **复杂度说明**：在整数容量网络上，Ford–Fulkerson 算法最多执行 $\\mathcal{O}(C)$ 次增广，每次 BFS/DFS 耗时 $\\mathcal{O}(m)$，总复杂度 $\\mathcal{O}(mC)$；改用最短增广路径（Edmonds–Karp）后可收紧至 $\\mathcal{O}(nm^2)$。`,
    transcript: '[00:02:14] 今天我们开始讲图论里的网络流与最大流最小割定理……\n[00:17:59] 大家看黑板这张图，从 s 到 t 的流值必须同时满足容量约束和流守恒……\n[00:41:20] 为什么要引入反向边？因为贪心选路径可能会堵死后续更优的流量分配。',
  },
  {
    id: 'local-cn-09',
    source: 'local',
    status: 'approved',
    publishable: true,
    can_reprocess: false,
    approved: true,
    course_id: '103',
    course_title: '计算机网络',
    term: '2026-2027 秋季学期',
    title: '第 09 讲 TCP 拥塞控制',
    lecture_date: '2026-12-21',
    sub_id: 'sub-cn-09',
    version: 'sha256:41c80b12',
    summary_model: 'Qwen3-ASR-1.7B + Gemini 2.5 Pro',
    has_transcript: true,
    summary: `## 一、拥塞控制的四个阶段

TCP 发送端维护拥塞窗口 \`cwnd\` 与慢启动阈值 \`ssthresh\`：

- **慢启动（Slow Start）**：每个 RTT 内 \`cwnd\` 指数翻倍，直到达到 \`ssthresh\`。
- **拥塞避免（Congestion Avoidance）**：每个 RTT 仅线性增长 1 MSS。
- **快重传（Fast Retransmit）**：连续收到 3 个重复 ACK 时立刻重传丢失报文段。
- **快恢复（Fast Recovery）**：将 \`ssthresh\` 设为当前 \`cwnd / 2\`，避免直接回落到 1 MSS。

$$\\text{吞吐量} \\approx \\frac{0.75 \\times W}{\\text{RTT}}$$`,
    transcript: '[00:08:12] TCP 拥塞控制和流量控制解决的是完全不同的两个问题……',
  },
  {
    id: 'remote-ds-07',
    source: 'remote',
    status: 'published',
    course_id: '101',
    course_title: '数据结构',
    term: '2026-2027 秋季学期',
    title: '第 07 讲 平衡二叉搜索树',
    lecture_date: '2026-12-15',
    summary_model: 'DeepSeek Reasoner',
    has_transcript: true,
    summary: `## 一、AVL 树的平衡因子

任意节点的左右子树高度差满足 $|h_L - h_R| \\le 1$。插入失衡分为四种情形：LL、RR 单旋与 LR、RL 双旋，树高严格保持在 $\\mathcal{O}(\\log n)$。

## 二、红黑树性质

1. 每个节点非红即黑；
2. 根节点为黑色；
3. 红色节点的子节点必须为黑色；
4. 任意节点到叶子路径上的黑高相同。`,
  },
  {
    id: 'remote-os-05',
    source: 'remote',
    status: 'published',
    course_id: '102',
    course_title: '操作系统',
    term: '2026-2027 秋季学期',
    title: '第 05 讲 虚拟内存管理',
    lecture_date: '2026-12-14',
    summary_model: 'DeepSeek Reasoner',
    summary: `## 一、分页与多级页表

32 位地址空间若采用单级页表将占用 4 MB 连续物理内存；改为两级页表后仅需为活跃区间分配二级页表。

$$\\text{有效访问时间 EAT} = \\alpha (t_{\\text{TLB}} + t_{\\text{mem}}) + (1 - \\alpha)(t_{\\text{TLB}} + 2 t_{\\text{mem}})$$`,
  },
  {
    id: 'remote-os-04',
    source: 'remote',
    status: 'published',
    course_id: '102',
    course_title: '操作系统',
    term: '2026-2027 秋季学期',
    title: '第 04 讲 进程与线程调度',
    lecture_date: '2026-12-09',
    summary_model: 'Gemini 2.5 Pro',
    summary: `## 一、经典调度算法比较

- **FCFS**：实现简单，但存在护航效应；
- **SJF / SRTF**：理论上平均等待时间最短，但需要预测突发时间；
- **RR 时间片轮转**：兼顾交互响应速度；
- **MLFQ 多级反馈队列**：根据历史行为动态调整优先级。`,
  },
  {
    id: 'remote-la-06',
    source: 'remote',
    status: 'published',
    course_id: '104',
    course_title: '线性代数',
    term: '2026-2027 秋季学期',
    title: '第 06 讲 特征值与谱分解',
    lecture_date: '2026-12-11',
    summary_model: 'DeepSeek Reasoner',
    summary: `## 实对称矩阵谱定理

任意实对称矩阵 $A = A^\\top$ 均可正交对角化：

$$A = Q \\Lambda Q^\\top = \\sum_{i=1}^n \\lambda_i q_i q_i^\\top$$`,
  },
];

export const DEMO_ANNOTATIONS: AnnotationItem[] = [
  {
    id: 'ann_demo_001',
    lecture_key: 'sub-ds-08',
    note_id: 'local-ds-08',
    course_id: '101',
    course_title: '数据结构',
    lecture_title: '第 08 讲 图与网络流',
    date: '2026-12-22',
    term_label: '2026-2027 秋季学期',
    kind: 'highlight',
    heading: '三、最大流最小割定理',
    quote: '最大流最小割定理三个等价命题',
    tag: '考试重点',
    priority: 1,
    labels: [],
    links: [],
    passages: [],
    note: '期末高频证明题，注意构造 A = {s 在残差网络可达的点}',
    created_at: 1766499600,
    updated_at: 1766499600,
    deleted_at: null,
  },
  {
    id: 'ann_demo_002',
    lecture_key: 'sub-cn-09',
    note_id: 'local-cn-09',
    course_id: '103',
    course_title: '计算机网络',
    lecture_title: '第 09 讲 TCP 拥塞控制',
    date: '2026-12-21',
    term_label: '2026-2027 秋季学期',
    kind: 'highlight',
    heading: '一、拥塞控制的四个阶段',
    quote: '快恢复将 ssthresh 设为当前 cwnd / 2',
    tag: '待复习',
    priority: 0,
    labels: [],
    links: [],
    passages: [],
    note: '对比 Tahoe 与 Reno 的差异',
    created_at: 1766394600,
    updated_at: 1766394600,
    deleted_at: null,
  },
];

export const DEMO_QUEUE: QueueStatus = {
  running: true,
  busy: true,
  paused: false,
  pausing: false,
  active_job: '2026122401',
  active_jobs: ['2026122401'],
  last_scan: '3 分钟前',
  sync_state: 'outdated',
  sync_remote_sha: 'a8f12c9',
  sync_local_sha: 'b4e901d',
  ready: [
    {
      id: 'lec-net-10',
      sub_id: 'lec-net-10',
      course_id: '103',
      course_title: '计算机网络',
      term: '2026–2027 秋季学期',
      title: '第 10 讲 路由算法与 OSPF',
      lecture_date: '2026-12-24',
      date: '2026-12-24',
      duration_min: 92,
    },
    {
      id: 'lec-os-06',
      sub_id: 'lec-os-06',
      course_id: '102',
      course_title: '操作系统',
      term: '2026–2027 秋季学期',
      title: '第 06 讲 文件系统与日志结构',
      lecture_date: '2026-12-23',
      date: '2026-12-23',
      duration_min: 88,
    },
  ],
  jobs: [
    {
      id: '2026122401',
      kind: 'campus',
      title: '第 09 讲 动态规划进阶',
      course_title: '数据结构',
      lecture_date: '2026-12-24',
      status: 'running',
      raw_status: 'running',
      status_label: '正在本机识别',
      stage: '本机识别',
      stage_key: 'asr',
      stage_index: 3,
      stage_total: 7,
      done_blocks: 18,
      total_blocks: 26,
      progress: 18 / 26,
      elapsed_s: 680,
      eta_s: 285,
      model: 'Qwen3-ASR-1.7B · CUDA',
      checkpoint_age_s: 12,
      error: null,
      review_blocked: false,
      note_id: null,
    },
    {
      id: '2026122201',
      kind: 'campus',
      title: '第 08 讲 图与网络流',
      course_title: '数据结构',
      lecture_date: '2026-12-22',
      status: 'completed',
      raw_status: 'complete',
      status_label: '已完成',
      stage: '待审核',
      stage_key: 'review',
      stage_index: 6,
      stage_total: 7,
      done_blocks: 24,
      total_blocks: 24,
      progress: 1,
      elapsed_s: 842,
      eta_s: null,
      model: 'Qwen3-ASR-1.7B · CUDA',
      error: null,
      review_blocked: false,
      note_id: 'local-ds-08',
    },
  ],
};

export const DEMO_HARDWARE_HISTORY: HardwareSample[] = Array.from({ length: 36 }, (_, idx) => {
  const t = idx / 35;
  const wave = Math.sin(idx * 0.42) * 8 + Math.cos(idx * 0.21) * 5;
  return {
    ts: Date.now() / 1000 - (35 - idx) * 20,
    gpu_util: Math.round(Math.max(25, Math.min(96, 68 + wave + t * 14))),
    gpu_power_w: Number((145 + wave * 3.2 + t * 28).toFixed(1)),
    vram_used_gb: Number((5.8 + t * 0.9 + Math.sin(idx * 0.3) * 0.2).toFixed(1)),
    vram_total_gb: 12.0,
    ram_used_gb: Number((11.2 + Math.sin(idx * 0.25) * 0.6).toFixed(1)),
    ram_total_gb: 32.0,
    cpu_util: Math.round(Math.max(10, 22 + Math.cos(idx * 0.38) * 9)),
    temp_c: Math.round(58 + t * 6 + Math.sin(idx * 0.4) * 2),
    gpu_name: 'NVIDIA GeForce RTX 4070',
  };
});

export const DEMO_ATTENTION: AttentionItem[] = [
  {
    id: 'att-review-1',
    kind: 'review',
    title: '数据结构 · 第 08 讲 待审核',
    subtitle: '已完成摘要与配图，请核对后推送至笔记库',
    target_section: 'notes',
    note_id: 'local-ds-08',
    created_at: '10 分钟前',
  },
  {
    id: 'att-push-1',
    kind: 'push',
    title: '计算机网络 · 第 09 讲 待推送',
    subtitle: '已审核通过，等待同步到 GitHub data 分支',
    target_section: 'workbench',
    target_tab: 'sync',
    created_at: '2 小时前',
  },
];

export const DEMO_MATERIALS: Record<string, MaterialFile[]> = {
  '101': [
    { id: 'pdf-1', name: '第08讲-最大流与最小割.pdf', path: 'D:\\Courses\\DS\\第08讲-最大流与最小割.pdf', digest: '9c31ae77f1d2', pages: 42, status: 'ok' },
    { id: 'pdf-2', name: '算法导论-流网络章节摘录.pdf', path: 'D:\\Courses\\DS\\算法导论-流网络章节摘录.pdf', digest: '51b84d22e9a0', pages: 64, status: 'ok' },
  ],
  '103': [
    { id: 'pdf-3', name: '计算机网络-拥塞控制讲义.pdf', path: 'D:\\Courses\\CN\\拥塞控制讲义.pdf', digest: '1f44b2c88e01', pages: 36, status: 'changed' },
  ],
};

export const DEMO_SETTINGS: SettingsSnapshot = {
  configured: ['STUID', 'UISPSW', 'DB_ENCRYPTION_KEY', 'DEEPSEEK_API_KEY', 'COURSE_IDS'],
  reader_missing: [],
  campus_missing: [],
  recognition_missing: ['cuda'],
  gpu: 'NVIDIA GeForce RTX 4070 (示例遥测)',
  missing: ['cuda'],
  model_path: 'C:\\Users\\Lumen\\.cache\\huggingface\\hub\\models--Qwen--Qwen3-ASR-1.7B',
  vad_path: 'assets/models/silero_vad.onnx',
  course_ids: '101,102,103,104,105',
  cloud_courses: '101,102,103',
  local_course_mode: 'custom',
  workspace_mode: 'project',
  doubao_enabled: false,
  agy_enabled: true,
  agy_available: true,
  agy_model: 'gemini-2.5-pro',
  repository: 'Lucasuiii/iCourseNotes',
  suggested_project: null,
  ffmpeg_path: '',
  local_cli_agents: {
    antigravity: { available: true, path: 'C:\\Users\\Student\\.local\\bin\\agy.exe', label: 'Antigravity' },
    claude: { available: true, path: 'C:\\Users\\Student\\.local\\bin\\claude.exe', label: 'Claude Code' },
    codex: { available: false, path: '', label: 'Codex' },
  },
  cuda_env: {
    state: 'not_installed',
    deps_installed: false,
    cuda_build: false,
    gpu_available: false,
    torch_version: null,
    cuda_version: null,
    qwen_asr_version: null,
    gpu_name: null,
    gpu_error: null,
    site_dir: 'C:\\Users\\Student\\AppData\\Local\\iCourseNotes\\cuda-site',
    pinned_torch: '2.11.0+cu128',
    pinned_qwen_asr: '0.0.6',
    message: '尚未安装 CUDA 版 PyTorch 与 Qwen3-ASR；阅读、同步、批注与 PDF 导出不受影响。',
  },
  ai: {
    primary: 'srv-deepseek',
    tasks: {
      summary: { service: 'srv-deepseek' },
      review: { service: 'srv-gemini' },
      handout: { service: 'srv-gemini', model: 'gemini-2.5-flash' },
      vision: { service: 'srv-gemini' },
    },
    services: [
      { id: 'srv-agy', name: 'Antigravity（本机 CLI）', kind: 'antigravity', base: '', model: 'gemini-4-neon-medium', effort: null, maxTokens: 8192, has_key: false },
      { id: 'srv-deepseek', name: 'DeepSeek 官方', kind: 'deepseek', base: 'https://api.deepseek.com/v1', model: 'deepseek-reasoner', effort: 'high', has_key: true, maxTokens: 8192 },
      { id: 'srv-gemini', name: 'Gemini OpenAI 兼容', kind: 'openai', base: 'https://generativelanguage.googleapis.com/v1beta/openai', model: 'gemini-2.5-pro', effort: null, has_key: true, maxTokens: 8192 },
      { id: 'srv-claude', name: 'Claude Code（本机 CLI）', kind: 'claude', base: '', model: 'claude-sonnet-4', effort: 'medium', maxTokens: 8192, has_key: false },
    ],
  },
};

export const DEMO_PROMPTS: SummaryPromptsSnapshot = {
  active_profile_id: 'default',
  profiles: [
    {
      id: 'default',
      name: '严谨学术笔记（默认）',
      instructions: '保留完整推导步骤与符号定义，使用规范 LaTeX 公式；优先核对板书与口述中的作业截止时间。',
      builtin: true,
    },
    {
      id: 'exam-review',
      name: '考前速览重点',
      instructions: '将定理结论、适用条件和典型反例提炼到每节开头，适当压缩重复推导。',
    },
  ],
  courses: {
    '101': '强调时间/空间复杂度分析，尽量给出伪代码关键不变量。',
    '103': '遇到协议状态机时用简明列表标出触发条件与状态转移。',
  },
};

export const DEMO_REMOTE_COMPARE: RemoteComparison = {
  note_id: 'local-cn-09',
  title: '计算机网络 · 第 09 讲 TCP 拥塞控制',
  conflict: true,
  remote_sha: '7a32f9e1',
  local_sha: '41c80b12',
  remote_chars: 3240,
  local_chars: 4180,
  remote_figures: 2,
  local_figures: 4,
  remote_model: 'DeepSeek Chat',
  local_model: 'Qwen3-ASR-1.7B + Gemini 2.5 Pro',
  remote_excerpt: '## 一、拥塞控制基础\n\nTCP 通过 cwnd 动态调节发送速率，在丢包时按乘性减原则收缩窗口。',
  local_excerpt: '## 一、拥塞控制的四个阶段\n\n新增 BBR 与 Cubic 课堂板书对比图（共 4 张原图），并补全 3 个重复 ACK 触发快重传的推导。',
};

export const DEMO_MCP_STATUS: McpStatusInfo = {
  ok: true,
  server_available: true,
  python_available: true,
  configured: true,
  up_to_date: false,
  config_error: null,
  config_path: 'C:\\Users\\Student\\.gemini\\config\\mcp_config.json',
  server_path: 'runtime-bundle\\windows_app\\mcp_server.py',
  notes_count: 14,
  connected_count: 1,
  up_to_date_count: 1,
  detected_count: 2,
  snippet_json: JSON.stringify(
    {
      mcpServers: {
        icoursenotes: {
          command: 'python.exe',
          args: ['-m', 'windows_app.mcp_server', '--workspace', 'C:\\Users\\Student\\AppData\\Local\\iCourseNotes'],
        },
      },
    },
    null,
    2
  ),
  snippet_toml:
    '[mcp_servers.icoursenotes]\ncommand = "python.exe"\nargs = ["-m", "windows_app.mcp_server", "--workspace", "C:\\\\Users\\\\Student\\\\AppData\\\\Local\\\\iCourseNotes"]',
  agents: [
    {
      id: 'antigravity',
      name: 'Antigravity',
      format: 'json',
      detected: true,
      configured: true,
      up_to_date: true,
      config_error: null,
      config_path: 'C:\\Users\\Student\\.gemini\\config\\mcp_config.json',
      short_path: '~/.gemini/config/mcp_config.json',
    },
    {
      id: 'claude_code',
      name: 'Claude Code',
      format: 'json',
      detected: true,
      configured: false,
      up_to_date: false,
      config_error: null,
      config_path: 'C:\\Users\\Student\\.claude.json',
      short_path: '~/.claude.json',
    },
    {
      id: 'codex',
      name: 'Codex',
      format: 'toml',
      detected: false,
      configured: false,
      up_to_date: false,
      config_error: null,
      config_path: 'C:\\Users\\Student\\.codex\\config.toml',
      short_path: '~/.codex/config.toml',
    },
  ],
};
