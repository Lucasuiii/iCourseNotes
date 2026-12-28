import {
  DEMO_ACCOUNTS,
  DEMO_ANNOTATIONS,
  DEMO_ATTENTION,
  DEMO_COURSES,
  DEMO_HARDWARE_HISTORY,
  DEMO_MATERIALS,
  DEMO_MCP_STATUS,
  DEMO_NOTES,
  DEMO_PROFILE,
  DEMO_PROMPTS,
  DEMO_QUEUE,
  DEMO_REMOTE_COMPARE,
  DEMO_SETTINGS,
} from './demoData';
import { canonical, lectureKeyOf, noteIdentity } from './noteIdentity';
import { DEFAULT_PREFERENCES } from './theme';
import type { AnnotationItem, HardwareSample, NoteMeta, ReaderState, UiPreferences } from './types';

const DEMO_LS_PREFS = 'ics.demo.prefs';
const DEMO_LS_STATE = 'ics.demo.readerState';

// Synthetic, in-memory responses only. Demo builds must never start local providers.
const questions = new Map<string, { noteID: string; step: number; lookup: boolean }>();
let threads: unknown[] = [];

const demoState = {
  annotations: [...DEMO_ANNOTATIONS],
  queue: structuredClone(DEMO_QUEUE),
  notes: DEMO_NOTES.map((n) => ({ ...n })),
  attention: [...DEMO_ATTENTION],
  materials: structuredClone(DEMO_MATERIALS),
  prompts: structuredClone(DEMO_PROMPTS),
  settings: structuredClone(DEMO_SETTINGS),
  mcp: structuredClone(DEMO_MCP_STATUS),
  localTopics: {} as Record<string, string>,
  hardwareTick: 0,
};

function readLocalJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
  } catch {
    return fallback;
  }
}

function writeLocalJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore storage quota issues in demo mode.
  }
}

function annotationMatchesNote(
  ann: AnnotationItem,
  targetNote: Partial<NoteMeta> | undefined,
  rawNoteId: string
): boolean {
  if (ann.deleted_at) return false;
  if (noteIdentity.matchesAnnotation(ann, targetNote, rawNoteId)) return true;
  if (String(ann.lecture_key ?? '').trim()) return false;
  const canonTarget = canonical(rawNoteId || targetNote?.id);
  const canonAnn = canonical(ann.note_id);
  if (rawNoteId && ann.note_id === rawNoteId) return true;
  return Boolean(canonTarget && canonAnn && canonAnn === canonTarget);
}

export function getDemoHardwareHistory(): HardwareSample[] {
  return DEMO_HARDWARE_HISTORY;
}

export function demoDispatch(method: string, params: Record<string, unknown>): unknown {
  switch (method) {
    case 'question.load': return { workspace: 'demo', threads: structuredClone(threads) };
    case 'question.save':
      threads = structuredClone(params.threads as unknown[]);
      return {};
    case 'question.models':
      return { models: [{ id: 'demo', label: '演示模型', kind: 'demo', model: 'demo', efforts: [] }] };
    case 'question.start': {
      const thread = params.thread as { noteID: string; scope: string };
      questions.set(String(params.requestId), { noteID: thread.noteID, step: 0, lookup: thread.scope !== 'selection' });
      return {};
    }
    case 'question.release': return {};
    case 'question.stop':
      questions.delete(String(params.requestId));
      return {};
    case 'question.poll': {
      const id = String(params.requestId);
      const run = questions.get(id);
      if (!run) return { done: true, events: [] };
      const step = run.step++;
      if (step === 0 && run.lookup) return { events: [{ kind: 'activity', text: '正在查阅笔记' }], done: false };
      if (step === 5 && run.lookup) return { events: [
        { kind: 'tool', text: '查阅笔记 · 演示' }, { kind: 'reference', text: run.noteID },
      ], done: false };
      if (step === 6) return { events: [{ kind: 'summary', text: '演示推理摘要，未调用真实模型。' }], done: false };
      if (step < 10) return { events: [], done: false };
      questions.delete(id);
      return { events: [{ kind: 'answer', text: '这是**随读提问**的本地演示回答。可试用复制、收藏和保存批注。' }], done: true };
    }
    case 'rpc.ping':
      return { pong: true, mode: 'demo' };
    case 'status.get':
      return structuredClone(demoState.queue);
    case 'hardware.sample': {
      demoState.hardwareTick += 1;
      const base = DEMO_HARDWARE_HISTORY[DEMO_HARDWARE_HISTORY.length - 1];
      const wave = Math.sin(demoState.hardwareTick * 0.55);
      const sample: HardwareSample = {
        ...base,
        ts: Date.now() / 1000,
        gpu_util: Math.round(Math.max(15, Math.min(99, base.gpu_util + wave * 6))),
        gpu_power_w: Number((base.gpu_power_w + wave * 18).toFixed(1)),
        cpu_util: Math.round(Math.max(8, Math.min(85, base.cpu_util + Math.cos(demoState.hardwareTick * 0.7) * 5))),
        temp_c: Math.round(Math.max(42, Math.min(82, base.temp_c + wave * 2))),
      };
      return sample;
    }
    case 'attention.list':
      return [...demoState.attention];
    case 'attention.acknowledge': {
      const ids = new Set((params.ids as string[]) || []);
      demoState.attention = demoState.attention.filter((item) => !ids.has(item.id));
      return { ok: true };
    }
    case 'notes.list':
      return demoState.notes.map(({ summary: _s, transcript: _t, figures: _f, ...meta }): NoteMeta => meta);
    case 'notes.read':
    case 'notes.display': {
      const note = demoState.notes.find((n) => n.id === params.note_id);
      if (!note) throw new Error('未找到该笔记。');
      return structuredClone(note);
    }
    case 'notes.search': {
      const q = String(params.query || '').trim().toLowerCase();
      if (!q) return { ids: demoState.notes.map((n) => n.id), unreadable: 0 };
      const ids = demoState.notes
        .filter((n) =>
          [n.title, n.course_title, n.summary, n.transcript || '', n.lecture_date].join('\n').toLowerCase().includes(q)
        )
        .map((n) => n.id);
      return { ids, unreadable: 0 };
    }
    case 'notes.approve': {
      const target = demoState.notes.find((n) => n.id === params.note_id);
      if (target) {
        if (!target.publishable || target.status !== 'awaiting_review') {
          throw new Error('此笔记尚不能进入发布。');
        }
        target.status = 'approved';
        target.approved = true;
        target.can_reprocess = false;
      }
      demoState.attention = demoState.attention.filter((a) => !(a.kind === 'review' && a.note_id === params.note_id));
      return { ok: true };
    }
    case 'notes.approve_many': {
      const versions = (params.versions as Record<string, string>) || {};
      const skipped: string[] = [];
      Object.entries(versions).forEach(([id, ver]) => {
        const target = demoState.notes.find((n) => n.id === id);
        if (!target || !target.publishable || target.status !== 'awaiting_review' || !ver || target.version !== ver) {
          skipped.push(id);
          return;
        }
        target.status = 'approved';
        target.approved = true;
        target.can_reprocess = false;
      });
      return skipped;
    }
    case 'notes.reprocess':
      return { ok: true, stage: params.stage };
    case 'notes.export_markdown':
      return { ok: true, path: params.path };
    case 'annotations.list':
      return [...demoState.annotations];
    case 'annotations.for_note': {
      const noteId = String(params.note_id || '');
      const targetNote =
        (params.note as Partial<NoteMeta> | undefined) ||
        demoState.notes.find((n) => n.id === noteId || (Boolean(noteId) && canonical(n.id) === canonical(noteId)));
      return demoState.annotations.filter((a) => annotationMatchesNote(a, targetNote, noteId));
    }
    case 'annotations.upsert': {
      const payload = (params.payload || params) as Partial<AnnotationItem>;
      const now = Date.now() / 1000;
      const id = payload.id || `ann_${Date.now().toString(36)}`;
      const existing = demoState.annotations.find((a) => a.id === id);
      const targetNoteId = payload.note_id || existing?.note_id || '';
      const targetNote = demoState.notes.find(
        (n) => n.id === targetNoteId || (Boolean(targetNoteId) && canonical(n.id) === canonical(targetNoteId))
      );
      const derivedLectureKey = lectureKeyOf(targetNote, targetNoteId);
      const item: AnnotationItem = {
        id,
        lecture_key: payload.lecture_key || existing?.lecture_key || derivedLectureKey,
        note_id: targetNoteId,
        course_id: payload.course_id || existing?.course_id || '',
        course_title: payload.course_title || existing?.course_title || '',
        lecture_title: payload.lecture_title || existing?.lecture_title || '',
        date: payload.date || existing?.date || '',
        term_label: payload.term_label || existing?.term_label || '',
        kind: payload.kind === 'formula' ? 'formula' : 'highlight',
        heading: payload.heading || existing?.heading || '',
        quote: payload.quote || existing?.quote || '',
        prefix: payload.prefix ?? existing?.prefix ?? '',
        suffix: payload.suffix ?? existing?.suffix ?? '',
        formula_tex: payload.formula_tex ?? existing?.formula_tex ?? '',
        tag: payload.tag ?? existing?.tag ?? '',
        priority: payload.priority ?? existing?.priority ?? 0,
        labels: payload.labels ?? existing?.labels ?? [],
        links: payload.links ?? existing?.links ?? [],
        passages: payload.passages ?? existing?.passages ?? [],
        note: payload.note ?? existing?.note ?? '',
        created_at: existing?.created_at ?? payload.created_at ?? now,
        updated_at: now,
        deleted_at: null,
      };
      const idx = demoState.annotations.findIndex((a) => a.id === item.id);
      if (idx >= 0) demoState.annotations[idx] = item;
      else demoState.annotations.unshift(item);
      return item;
    }
    case 'annotations.delete':
      demoState.annotations = demoState.annotations.filter((a) => a.id !== params.id);
      return { ok: true };
    case 'courses.list':
      return DEMO_COURSES;
    case 'queue.scan':
      demoState.queue.last_scan = '刚刚';
      return { found: structuredClone(demoState.queue.ready), last_scan: demoState.queue.last_scan };
    case 'queue.enqueue': {
      const ids = new Set(((params.lecture_ids as string[]) || []).map(String));
      const picked = demoState.queue.ready.filter((r) => ids.has(String(r.id)));
      picked.forEach((r, idx) => {
        demoState.queue.jobs.unshift({
          id: `${Date.now()}${idx}`,
          kind: 'campus',
          title: r.title,
          course_title: r.course_title,
          lecture_date: r.lecture_date,
          status: idx === 0 && demoState.queue.paused ? 'paused' : 'queued',
          raw_status: idx === 0 && demoState.queue.paused ? 'paused' : 'queued',
          status_label: idx === 0 && demoState.queue.paused ? '已暂停' : '排队中',
          stage: '获取音频',
          stage_key: 'acquisition',
          stage_index: 0,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 24,
          elapsed_s: 0,
          eta_s: 840,
          model: 'Qwen3-ASR-1.7B · CUDA',
          error: null,
          review_blocked: false,
          note_id: null,
        });
      });
      demoState.queue.ready = demoState.queue.ready.filter((r) => !ids.has(String(r.id)));
      demoState.queue.running = demoState.queue.jobs.some((j) => j.status === 'running');
      demoState.queue.busy = demoState.queue.running;
      return structuredClone(demoState.queue);
    }
    case 'queue.enqueue_file':
      demoState.queue.jobs.unshift({
        id: `${Date.now()}`,
        kind: 'file',
        title: String(params.title || '本地音频转录'),
        course_title: String(params.course_title || '本地导入'),
        lecture_date: new Date().toISOString().slice(0, 10),
        status: 'running',
        raw_status: 'running',
        status_label: '正在本机识别',
        stage: '本机识别',
        stage_key: 'asr',
        stage_index: 2,
        stage_total: 4,
        done_blocks: 3,
        total_blocks: 14,
        elapsed_s: 64,
        eta_s: 210,
        model: 'Qwen3-ASR-1.7B · CUDA',
        error: null,
        review_blocked: false,
        note_id: null,
      });
      demoState.queue.running = true;
      demoState.queue.busy = true;
      return structuredClone(demoState.queue);
    case 'queue.pause':
      demoState.queue.paused = true;
      demoState.queue.running = false;
      demoState.queue.busy = false;
      demoState.queue.pausing = false;
      demoState.queue.jobs.forEach((j) => {
        if (j.status === 'running') {
          j.status = 'paused';
          j.raw_status = 'paused';
          j.status_label = '已暂停';
        }
      });
      return structuredClone(demoState.queue);
    case 'queue.resume':
      demoState.queue.paused = false;
      demoState.queue.pausing = false;
      demoState.queue.jobs.forEach((j) => {
        if (j.status === 'paused' || j.status === 'queued') {
          j.status = 'running';
          j.raw_status = 'running';
          j.status_label = `正在${j.stage}`;
        }
      });
      demoState.queue.running = demoState.queue.jobs.some((j) => j.status === 'running');
      demoState.queue.busy = demoState.queue.running;
      return structuredClone(demoState.queue);
    case 'sync.notes':
      demoState.queue.sync_local_sha = demoState.queue.sync_remote_sha;
      demoState.queue.sync_state = 'up_to_date';
      demoState.queue.sync_synced_at = Date.now() / 1000;
      return { ok: true, revision: demoState.queue.sync_local_sha, message: '已同步最新笔记与批注' };
    case 'notes.related_corpus':
      return demoState.notes.map((n) => ({
        id: n.id,
        course_id: String(n.course_id),
        term: n.term,
        date: n.lecture_date,
        course_title: n.course_title,
        title: n.title,
        summary: n.summary,
      }));
    case 'notes.export_payload': {
      const target = demoState.notes.find((n) => n.id === params.note_id);
      if (!target) throw new Error('未找到该笔记。');
      const note = structuredClone(target) as unknown as Record<string, unknown>;
      if (!params.images) {
        note.figures = { figures: [] };
      } else if (Array.isArray(note.figures)) {
        note.figures = { figures: note.figures };
      }
      if (!params.transcript) delete note.transcript;
      const anns = params.include_annotations
        ? demoState.annotations.filter((a) => annotationMatchesNote(a, target, target.id))
        : [];
      return {
        note,
        annotations: anns,
        stem: `${target.course_title}-${target.lecture_date}-${target.title}`,
      };
    }
    case 'notes.plan_export_paths': {
      const dir = String(params.directory || '');
      const notes = (params.notes as Array<Record<string, unknown>>) || [];
      const suffix = String(params.suffix || '.pdf');
      const sep = dir.includes('\\') ? '\\' : '/';
      const used = new Set<string>();
      const paths = notes.map((note) => {
        const raw = [note.date, note.course_title, note.title].filter(Boolean).join(' · ') || '笔记';
        const clean = raw.replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 130).trim() || '笔记';
        let name = `${clean}${suffix}`;
        let i = 2;
        while (used.has(name.toLowerCase())) {
          name = `${clean} (${i})${suffix}`;
          i += 1;
        }
        used.add(name.toLowerCase());
        return `${dir}${dir.endsWith(sep) ? '' : sep}${name}`;
      });
      return { paths };
    }
    case 'notes.export_markdown_batch':
      return { ok: true, count: ((params.note_ids as string[]) || []).length, paths: [] };
    case 'notes.merge_pdf':
      return { ok: true, path: params.output_path };
    case 'annotations.export_markdown':
      return { ok: true, path: params.path };
    case 'sync.compare_remote':
      return { ...DEMO_REMOTE_COMPARE, note_id: String(params.note_id || DEMO_REMOTE_COMPARE.note_id) };
    case 'sync.keep_remote':
      return { ok: true };
    case 'sync.publish': {
      const targetId = params.note_id as string | undefined;
      if (targetId) {
        const n = demoState.notes.find((x) => x.id === targetId);
        if (n) n.status = 'published';
      }
      return { status: 'published', message: '已推送并核对云端笔记。' };
    }
    case 'sync.publish_many': {
      const requests = (params.requests as Array<{ note_id: string }>) || [];
      const results = requests.map((req) => {
        const n = demoState.notes.find((x) => x.id === req.note_id);
        if (!n || n.status !== 'approved') {
          return { note_id: req.note_id, status: 'failed', message: '请先审核通过' };
        }
        n.status = 'published';
        return { note_id: req.note_id, status: 'published', message: '已推送' };
      });
      return { results };
    }
    case 'sync.local_titles':
      return demoState.notes
        .filter((n) => n.sub_id)
        .map((n) => ({
          sub_id: n.sub_id as string,
          course_id: String(n.course_id),
          course_title: n.course_title,
          title: n.title,
          lecture_date: n.lecture_date,
          date: n.lecture_date,
          shared_topic: '',
          local_topic: demoState.localTopics[n.sub_id as string] || '',
        }));
    case 'sync.save_local_title': {
      const sid = String(params.sub_id || '');
      const topic = String(params.topic || '').trim();
      if (topic && (topic.length < 2 || topic.length > 20)) {
        throw new Error('课次标题需为 2 至 20 个可显示字符');
      }
      if (topic) demoState.localTopics[sid] = topic;
      else delete demoState.localTopics[sid];
      return { ok: true };
    }
    case 'materials.references':
      return structuredClone(demoState.materials);
    case 'materials.add': {
      const course = String(params.course);
      const filePath = String(params.path || '');
      const existing = demoState.materials[course] || [];
      const item = {
        id: `pdf-${Date.now()}`,
        name: filePath.split(/[\\/]/).pop() || filePath,
        path: filePath,
        digest: 'demo000000000000000000000000000000000000000000000000000000000000',
        pages: 24,
        status: 'ok' as const,
      };
      demoState.materials[course] = [...existing, item];
      return { ok: true, references: structuredClone(demoState.materials), added: true };
    }
    case 'materials.save':
      demoState.materials[String(params.course)] = (params.files as typeof demoState.materials[string]) || [];
      return { ok: true, references: structuredClone(demoState.materials) };
    case 'materials.generate': {
      const target = demoState.notes.find((n) => n.id === params.note_id);
      if (target) target.handout_edition = true;
      return { ok: true, note: target };
    }
    case 'materials.restore': {
      const target = demoState.notes.find((n) => n.id === params.note_id);
      if (target) target.handout_edition = false;
      return { ok: true, note: target };
    }
    case 'settings.get':
      return structuredClone(demoState.settings);
    case 'settings.save': {
      const payload = (params.payload || {}) as Record<string, unknown>;
      if (payload.local_course_mode) {
        demoState.settings.local_course_mode = payload.local_course_mode as 'follow' | 'custom';
      }
      if (typeof payload.COURSE_IDS === 'string') {
        demoState.settings.course_ids = payload.COURSE_IDS;
      }
      if (typeof payload.GITHUB_REPOSITORY === 'string' && payload.GITHUB_REPOSITORY.trim()) {
        demoState.settings.repository = payload.GITHUB_REPOSITORY.trim();
      }
      if (typeof payload.agy_enabled === 'boolean') {
        demoState.settings.agy_enabled = payload.agy_enabled;
      }
      if (typeof payload.agy_model === 'string') {
        demoState.settings.agy_model = payload.agy_model;
      }
      if (payload.ai_profiles && typeof payload.ai_profiles === 'object') {
        const incoming = payload.ai_profiles as typeof demoState.settings.ai;
        const prevById = new Map(demoState.settings.ai.services.map((s) => [s.id, s]));
        demoState.settings.ai = {
          primary: incoming.primary || '',
          tasks: structuredClone(incoming.tasks || {}),
          services: (incoming.services || []).map((s) => {
            const prev = prevById.get(s.id);
            const hasKey = Boolean(s.key || s.has_key || (prev && prev.kind === s.kind && prev.base === s.base && prev.has_key));
            const clean = { ...s } as Record<string, unknown>;
            delete clean.key;
            clean.has_key = hasKey;
            return clean as typeof s;
          }),
        };
      }
      demoState.queue.ready = [];
      return { ok: true, ai: structuredClone(demoState.settings.ai) };
    }
    case 'settings.update_cloud':
      demoState.settings.cloud_courses = String(params.ids ?? '');
      return { ok: true };
    case 'prompts.get':
      return structuredClone(demoState.prompts);
    case 'prompts.save':
      demoState.prompts = structuredClone(params.payload as typeof demoState.prompts);
      return structuredClone(demoState.prompts);
    case 'ai.list_models':
      return [
        { id: 'gemini-2.5-pro', label: 'Gemini 2.5 Pro' },
        { id: 'gemini-2.5-flash', label: 'Gemini 2.5 Flash' },
        { id: 'deepseek-chat', label: 'DeepSeek Chat' },
        { id: 'deepseek-reasoner', label: 'DeepSeek Reasoner' },
        { id: 'claude-sonnet-4', label: 'Claude Sonnet 4' },
      ];
    case 'env.doctor':
      return structuredClone(demoState.settings);
    case 'env.progress':
      return {
        task: '',
        active: false,
        stage: 'idle',
        stage_label: '',
        percent: null,
        downloaded_bytes: null,
        total_bytes: null,
        detail: '',
        elapsed_s: 0,
        started_at: null,
        updated_at: null,
        error: null,
      };
    case 'env.prepare_model':
      return { ok: true, model_path: demoState.settings.model_path };
    case 'env.install_cuda':
      demoState.settings.cuda_env = {
        state: 'cuda_build_no_gpu',
        deps_installed: true,
        cuda_build: true,
        gpu_available: false,
        torch_version: '2.11.0+cu128',
        cuda_version: '12.8',
        qwen_asr_version: '0.0.6',
        gpu_name: null,
        gpu_error: '演示环境未挂载 NVIDIA GPU',
        site_dir: 'C:\\Users\\Student\\AppData\\Local\\iCourseNotes\\cuda-site',
        pinned_torch: '2.11.0+cu128',
        pinned_qwen_asr: '0.0.6',
        message: '已安装 CUDA 版 PyTorch（演示状态），未检测到可用 NVIDIA GPU。',
      };
      return structuredClone(demoState.settings.cuda_env);
    case 'env.install_ffmpeg':
      demoState.settings.ffmpeg_path = 'C:\\Users\\Student\\AppData\\Local\\iCourseNotes\\bin\\ffmpeg.exe';
      demoState.settings.missing = demoState.settings.missing.filter((m) => m !== 'ffmpeg');
      return { ok: true, ffmpeg_path: demoState.settings.ffmpeg_path, already_installed: false };
    case 'mcp.status':
      return structuredClone(demoState.mcp);
    case 'mcp.install': {
      const target = String(params.agent || 'all');
      demoState.mcp.agents = demoState.mcp.agents.map((a) =>
        target === 'all' ? (a.detected || a.configured ? { ...a, configured: true, up_to_date: true } : a) : a.id === target ? { ...a, configured: true, up_to_date: true } : a
      );
      const visible = demoState.mcp.agents.filter((a) => a.detected || a.configured);
      demoState.mcp.configured = demoState.mcp.agents.some((a) => a.configured);
      demoState.mcp.connected_count = visible.filter((a) => a.configured).length;
      demoState.mcp.up_to_date_count = visible.filter((a) => a.up_to_date).length;
      demoState.mcp.detected_count = visible.length;
      demoState.mcp.up_to_date = visible.length > 0 && visible.every((a) => a.up_to_date);
      return structuredClone(demoState.mcp);
    }
    case 'mcp.uninstall': {
      const target = String(params.agent || 'all');
      demoState.mcp.agents = demoState.mcp.agents.map((a) =>
        target === 'all' || a.id === target ? { ...a, configured: false, up_to_date: false } : a
      );
      const visible = demoState.mcp.agents.filter((a) => a.detected || a.configured);
      demoState.mcp.configured = demoState.mcp.agents.some((a) => a.configured);
      demoState.mcp.connected_count = visible.filter((a) => a.configured).length;
      demoState.mcp.up_to_date_count = visible.filter((a) => a.up_to_date).length;
      demoState.mcp.detected_count = visible.length;
      demoState.mcp.up_to_date = visible.length > 0 && visible.every((a) => a.up_to_date);
      return structuredClone(demoState.mcp);
    }
    case 'profile.github':
      return DEMO_PROFILE;
    case 'accounts.list':
      return { accounts: DEMO_ACCOUNTS, current: DEMO_ACCOUNTS[0].path };
    case 'accounts.create': {
      const acc = {
        id: `acc-${Date.now()}`,
        name: String(params.name || '新账号'),
        path: `C:\\Users\\Student\\AppData\\Local\\iCourseNotes\\Accounts\\${Date.now()}`,
      };
      DEMO_ACCOUNTS.push(acc);
      return acc;
    }
    case 'ui.get_preferences':
      return readLocalJson<UiPreferences>(DEMO_LS_PREFS, DEFAULT_PREFERENCES);
    case 'ui.save_preferences': {
      const next = { ...readLocalJson<UiPreferences>(DEMO_LS_PREFS, DEFAULT_PREFERENCES), ...params };
      writeLocalJson(DEMO_LS_PREFS, next);
      return next;
    }
    case 'ui.get_reader_state':
      return readLocalJson<ReaderState>(DEMO_LS_STATE, { last_note: 'local-ds-08', positions: {}, course_order: {}, setup_seen: true });
    case 'ui.save_reader_state': {
      const prev = readLocalJson<ReaderState>(DEMO_LS_STATE, { last_note: 'local-ds-08', positions: {}, course_order: {}, setup_seen: true });
      const next = {
        ...prev,
        ...params,
        positions: { ...prev.positions, ...((params.positions as Record<string, unknown>) || {}) },
        course_order: { ...prev.course_order, ...((params.course_order as Record<string, string[]>) || {}) },
      };
      writeLocalJson(DEMO_LS_STATE, next);
      return next;
    }
    case 'enrollment.start':
      return { stage: 'sms', phone: '8888', message: '演示模式：已向绑定手机号发送 6 位验证码。' };
    case 'enrollment.step':
      return params.action === 'bind' ? { stage: 'done', bound: true } : { stage: 'sms', wait: 60 };
    case 'enrollment.cancel':
      return { ok: true };
    default:
      return { ok: true };
  }
}
