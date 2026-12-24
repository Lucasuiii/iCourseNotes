export type Appearance = 'system' | 'light' | 'dark';
export type Surface = 'paper' | 'clean' | 'sage';
export type Accent = 'clay' | 'things' | 'linear' | 'perplexity' | 'bear' | 'graphite';
export type WindowMaterial = 'mica' | 'acrylic' | 'none';

export type AppSection = 'notes' | 'workbench';
export type WorkbenchTab =
  | 'recognize'
  | 'sync'
  | 'materials'
  | 'ai'
  | 'courses'
  | 'prompts'
  | 'workspace'
  | 'campus'
  | 'environment'
  | 'about';

export interface UiPreferences {
  appearance: Appearance;
  surface: Surface;
  accent: Accent;
  scale: number;
  export_annotations: boolean;
  material: WindowMaterial;
  low_memory_asr: boolean;
}

export interface ReaderState {
  last_note: string;
  positions: Record<string, unknown>;
  course_order: Record<string, string[]>;
  setup_seen: boolean;
}

export interface NoteMeta {
  id: string;
  source: 'remote' | 'local';
  status?: 'awaiting_review' | 'approved' | 'published' | 'failed' | 'local_only' | 'running';
  raw_status?: string;
  publishable?: boolean;
  can_reprocess?: boolean;
  approved?: boolean;
  course_id: string | number;
  course_title: string;
  term: string;
  title: string;
  lecture_date: string;
  sub_id?: string;
  version?: string;
  summary_model?: string;
  handout_edition?: boolean;
  has_transcript?: boolean;
}

export interface NotePayload extends NoteMeta {
  summary: string;
  transcript?: string;
  figures?: Array<{ id: string; data?: string; caption?: string; timestamp?: string }>;
  handout_citations?: Array<{ index: number; page: number; name?: string }>;
  katex_errors?: number;
}

export interface AnnotationItem {
  id: string;
  note_id: string;
  kind: 'highlight' | 'formula' | 'star' | 'note' | 'todo';
  text: string;
  comment?: string;
  heading?: string;
  anchor?: string;
  updated_at?: string;
}

export interface ReadyLecture {
  id: string;
  course_id: string;
  course_title: string;
  term: string;
  title: string;
  lecture_date: string;
  duration_min?: number;
  source?: string;
}

export interface JobStatus {
  id: string;
  kind: 'campus' | 'file';
  title: string;
  course_title: string;
  lecture_date: string;
  status: 'pending' | 'running' | 'paused' | 'completed' | 'failed';
  stage: string;
  stage_index: number;
  stage_total: number;
  done_blocks: number;
  total_blocks: number;
  elapsed_s: number;
  eta_s: number;
  model: string;
  error?: string;
  checkpoint_age_s?: number;
  version?: string;
}

export interface QueueStatus {
  jobs: JobStatus[];
  paused: boolean;
  ready: ReadyLecture[];
  last_scan?: string;
  sync_remote_sha?: string;
  sync_local_sha?: string;
}

export interface HardwareSample {
  ts: number;
  gpu_util: number;
  gpu_power_w: number;
  vram_used_gb: number;
  vram_total_gb: number;
  ram_used_gb: number;
  ram_total_gb: number;
  cpu_util: number;
  temp_c: number;
  gpu_name?: string;
}

export interface AttentionItem {
  id: string;
  kind: 'review' | 'push' | 'cloud' | 'failed';
  title: string;
  subtitle: string;
  target_section: AppSection;
  target_tab?: WorkbenchTab;
  note_id?: string;
  created_at: string;
}

export interface MaterialFile {
  id: string;
  name: string;
  path: string;
  digest: string;
  pages?: number;
  status?: 'ok' | 'changed' | 'missing';
}

export type AIServiceKind = 'openai' | 'anthropic' | 'deepseek' | 'antigravity' | 'claude' | 'codex';

export interface AIServiceProfile {
  id: string;
  name: string;
  kind: AIServiceKind;
  base?: string;
  model: string;
  effort?: string | null;
  maxTokens?: number;
  has_key?: boolean;
  key?: string;
  [extra: string]: unknown;
}

export interface ModelCatalogItem {
  id: string;
  label: string;
}

export type AITaskKey = 'summary' | 'review' | 'revision' | 'vision' | 'transcript' | 'handout';

export interface AITaskRoute {
  service?: string;
  model?: string;
}

export interface AISettings {
  primary: string;
  tasks: Partial<Record<AITaskKey, AITaskRoute>>;
  services: AIServiceProfile[];
}

export interface CudaEnvStatus {
  state: 'ready' | 'cuda_build_no_gpu' | 'cpu_torch_mismatch' | 'incomplete' | 'not_installed';
  deps_installed: boolean;
  cuda_build: boolean;
  gpu_available: boolean;
  torch_version?: string | null;
  cuda_version?: string | null;
  qwen_asr_version?: string | null;
  gpu_name?: string | null;
  gpu_error?: string | null;
  site_dir: string;
  pinned_torch?: string;
  pinned_qwen_asr?: string;
  message: string;
}

export interface SettingsSnapshot {
  configured: string[];
  reader_missing: string[];
  campus_missing: string[];
  recognition_missing: string[];
  gpu: string | null;
  missing: string[];
  model_path: string;
  vad_path: string;
  course_ids: string;
  cloud_courses: string;
  local_course_mode: 'follow' | 'custom';
  doubao_enabled: boolean;
  agy_enabled: boolean;
  agy_available: boolean;
  agy_model: string;
  repository: string;
  suggested_project: string | null;
  ai: AISettings;
  cuda_env?: CudaEnvStatus;
  ffmpeg_path?: string;
}

export interface SummaryStyleProfile {
  id: string;
  name: string;
  instructions: string;
  builtin?: boolean;
}

export interface SummaryPromptsSnapshot {
  active_profile_id: string;
  profiles: SummaryStyleProfile[];
  courses: Record<string, string>;
}

export interface RemoteComparison {
  note_id: string;
  title: string;
  conflict: boolean;
  remote_deleted?: boolean;
  remote_sha: string;
  local_sha: string;
  remote_chars: number;
  local_chars: number;
  remote_figures: number;
  local_figures: number;
  remote_model: string;
  local_model: string;
  remote_excerpt: string;
  local_excerpt: string;
}

export interface GithubProfile {
  name: string;
  login: string;
  avatar_data_url: string;
}

export interface AccountInfo {
  id: string;
  name: string;
  path: string;
}

export interface CourseItem {
  id: string;
  title: string;
  term: string;
  teacher?: string;
}

export interface RenderReport {
  katex: number;
  katexErrors: number;
  figures: number;
  unformattedMath?: number;
}

export interface ToastMessage {
  id: number;
  text: string;
  kind: 'info' | 'success' | 'error';
}
