import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { CoursePickerModal, LocalTitlesModal } from '../components/Modals';
import {
  RecognitionMonitor,
  useHardwareHistory,
  useQueueSnapshot,
} from '../lib/recognitionMonitor';
import type { CourseItem, HardwareSample, LocalTitleItem, QueueStatus } from '../lib/types';
import { RecognizeView } from '../views/RecognizeView';
import { SyncView } from '../views/SyncView';

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mount(node: React.ReactElement): { container: HTMLDivElement; root: Root; rerender: (el: React.ReactElement) => void } {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(node);
  });
  return {
    container,
    root,
    rerender: (el) => {
      act(() => {
        root.render(el);
      });
    },
  };
}

describe('Windows real RPC contract rendering', () => {
  const roots: Array<{ root: Root; container: HTMLDivElement }> = [];

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    while (roots.length > 0) {
      const entry = roots.pop()!;
      act(() => {
        entry.root.unmount();
      });
      entry.container.remove();
    }
    vi.useRealTimers();
  });

  it('renders normalized scan results and all real job statuses without NaN or crashes', () => {
    const queue: QueueStatus = {
      running: true,
      busy: true,
      paused: false,
      pausing: false,
      last_scan: '12:00:01',
      sync_state: 'unknown',
      sync_local_sha: null,
      sync_remote_sha: null,
      ready: [
        {
          id: '2001',
          sub_id: '2001',
          course_id: '101',
          course_title: '数据结构',
          term: '2026–2027 秋季学期',
          title: '图与网络流',
          lecture_date: '2026-12-24',
          date: '2026-12-24',
        },
      ],
      jobs: [
        {
          id: '1',
          kind: 'campus',
          title: '排队课',
          course_title: '数据结构',
          lecture_date: '2026-12-20',
          status: 'queued',
          raw_status: 'queued',
          status_label: '排队中',
          stage: '等待识别',
          stage_index: 0,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: null,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
        },
        {
          id: '2',
          kind: 'campus',
          title: '识别课',
          course_title: '数据结构',
          lecture_date: '2026-12-21',
          status: 'running',
          raw_status: 'running',
          status_label: '正在本机识别',
          stage: '本机识别',
          stage_index: 3,
          stage_total: 7,
          done_blocks: 6,
          total_blocks: 20,
          elapsed_s: 310,
          eta_s: 125,
          checkpoint_age_s: 8,
          model: 'Qwen3-ASR-1.7B · CUDA',
        },
        {
          id: '3',
          kind: 'campus',
          title: '暂停课',
          course_title: '数据结构',
          lecture_date: '2026-12-22',
          status: 'paused',
          raw_status: 'paused',
          status_label: '已暂停',
          stage: '获取音频',
          stage_index: 0,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: 60,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
        },
        {
          id: '4',
          kind: 'campus',
          title: '阻塞课',
          course_title: '数据结构',
          lecture_date: '2026-12-22',
          status: 'blocked',
          raw_status: 'blocked',
          status_label: '等待云端任务',
          stage: '等待云端任务',
          stage_index: 0,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: null,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
          error: '云端课堂任务正在运行。',
        },
        {
          id: '5',
          kind: 'campus',
          title: '失败课',
          course_title: '数据结构',
          lecture_date: '2026-12-22',
          status: 'failed',
          raw_status: 'failed',
          status_label: '需处理',
          stage: '生成笔记',
          stage_index: 4,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: 90,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
          error: 'SummaryReviewBlocked: 请确认',
          review_blocked: true,
        },
        {
          id: '6',
          kind: 'campus',
          title: '待审核课',
          course_title: '数据结构',
          lecture_date: '2026-12-23',
          status: 'awaiting_review',
          raw_status: 'awaiting_content_review',
          status_label: '待审核',
          stage: '待审核',
          stage_index: 6,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: null,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
          note_id: 'local:6',
        },
        {
          id: '7',
          kind: 'campus',
          title: '待推送课',
          course_title: '数据结构',
          lecture_date: '2026-12-23',
          status: 'awaiting_publication',
          raw_status: 'awaiting_publication',
          status_label: '待推送',
          stage: '待推送',
          stage_index: 6,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: null,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
          note_id: 'local:7',
        },
        {
          id: '8',
          kind: 'file',
          title: '录音.mp3',
          course_title: '本机导入',
          lecture_date: '2026-12-24',
          status: 'completed',
          raw_status: 'complete',
          status_label: '已完成',
          stage: '验证结果',
          stage_index: 3,
          stage_total: 4,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: 80,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
          note_id: 'local:8',
        },
      ],
    };

    const mounted = mount(
      <RecognizeView
        queue={queue}
        primaryModelName="deepseek-reasoner"
        scanning={false}
        onScan={() => {}}
        onOpenCoursePicker={() => {}}
        onImportAudio={() => {}}
        onEnqueue={() => {}}
        onPause={() => {}}
        onResume={() => {}}
        onOpenMaterials={() => {}}
      />
    );
    roots.push(mounted);

    const text = mounted.container.textContent || '';
    expect(text).not.toContain('NaN');
    expect(text).not.toContain('undefined');
    expect(text).toContain('24');
    expect(text).toContain('图与网络流');
    expect(text).toContain('排队中');
    expect(text).toContain('正在本机识别');
    expect(text).toContain('6 / 20 块 · 30%');
    expect(text).toContain('已暂停');
    expect(text).toContain('等待云端任务');
    expect(text).toContain('需处理');
    expect(text).toContain('待审核');
    expect(text).toContain('待推送');
    expect(text).toContain('已完成');
    expect(text).not.toContain('0 / 0 块');

    // User unchecks item -> remains unchecked on subsequent status update.
    const checkbox = mounted.container.querySelector('input[type="checkbox"]') as HTMLInputElement;
    expect(checkbox.checked).toBe(true);
    act(() => {
      checkbox.click();
    });
    expect(checkbox.checked).toBe(false);

    mounted.rerender(
      <RecognizeView
        queue={{ ...queue, last_scan: '12:00:05' }}
        primaryModelName="deepseek-reasoner"
        scanning={false}
        onScan={() => {}}
        onOpenCoursePicker={() => {}}
        onImportAudio={() => {}}
        onEnqueue={() => {}}
        onPause={() => {}}
        onResume={() => {}}
        onOpenMaterials={() => {}}
      />
    );
    expect((mounted.container.querySelector('input[type="checkbox"]') as HTMLInputElement).checked).toBe(false);
  });

  it('shows 远端状态未知 when remote SHA is missing instead of falsely claiming outdated', () => {
    const mounted = mount(
      <SyncView
        repository="Lucasuiii/iCourseNotes"
        queue={{ sync_state: 'unknown', sync_local_sha: 'abcdef1234567890', sync_remote_sha: null }}
        notes={[]}
        syncing={false}
        onSyncNotes={() => {}}
        onOpenBatchReview={() => {}}
        onOpenCompare={() => {}}
        onBatchPublish={() => {}}
        onOpenLocalTitles={() => {}}
        onGoToNote={() => {}}
      />
    );
    roots.push(mounted);

    const text = mounted.container.textContent || '';
    expect(text).toContain('远端状态未知');
    expect(text).not.toContain('有云端更新');
    expect(text).toContain('abcdef12');

    mounted.rerender(
      <SyncView
        repository="Lucasuiii/iCourseNotes"
        queue={{ sync_state: 'up_to_date', sync_local_sha: 'abcdef1234567890', sync_remote_sha: 'abcdef1234567890' }}
        notes={[]}
        syncing={false}
        onSyncNotes={() => {}}
        onOpenBatchReview={() => {}}
        onOpenCompare={() => {}}
        onBatchPublish={() => {}}
        onOpenLocalTitles={() => {}}
        onGoToNote={() => {}}
      />
    );
    expect(mounted.container.textContent).toContain('已是最新');
  });

  it('renders LocalTitlesModal and CoursePickerModal with real backend shapes', async () => {
    const onSave = vi.fn(async () => {});
    const items: LocalTitleItem[] = [
      {
        sub_id: '501',
        course_title: '数据结构',
        lecture_date: '2026-12-20',
        title: '原始课次标题',
        shared_topic: '云端主题',
        local_topic: '本机主题',
      },
    ];
    const titlesMount = mount(<LocalTitlesModal items={items} onClose={() => {}} onSave={onSave} />);
    roots.push(titlesMount);
    expect(titlesMount.container.textContent).toContain('2026-12-20');
    expect(titlesMount.container.textContent).toContain('云端主题');
    const input = titlesMount.container.querySelector('input') as HTMLInputElement;
    expect(input.value).toBe('本机主题');
    const saveBtn = Array.from(titlesMount.container.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === '保存'
    )!;
    await act(async () => {
      saveBtn.click();
    });
    expect(onSave).toHaveBeenCalledWith('501', '本机主题');

    const courses: CourseItem[] = [{ id: '101', title: '数据结构', teacher: '王教授', count: 12 }];
    const coursesMount = mount(
      <CoursePickerModal title="选课" courses={courses} selectedIds={[]} onClose={() => {}} onConfirm={() => {}} />
    );
    roots.push(coursesMount);
    const courseText = coursesMount.container.textContent || '';
    expect(courseText).toContain('ID 101 · 王教授 · 12 讲');
    expect(courseText).not.toContain('undefined');
  });

  it('isolates hardware and queue ticks from unrelated sibling components', async () => {
    let siblingRenders = 0;
    let queueRenders = 0;
    let hwRenders = 0;

    function Sibling() {
      siblingRenders += 1;
      return <div>sibling</div>;
    }

    function QueueConsumer({ monitor }: { monitor: RecognitionMonitor }) {
      queueRenders += 1;
      const q = useQueueSnapshot(monitor);
      return <div>{q.jobs[0]?.done_blocks ?? 0}</div>;
    }

    function HardwareConsumer({ monitor }: { monitor: RecognitionMonitor }) {
      hwRenders += 1;
      const history = useHardwareHistory(monitor);
      return <div>{history.length}</div>;
    }

    const baseQueue: QueueStatus = {
      running: true,
      busy: true,
      paused: false,
      ready: [],
      jobs: [
        {
          id: 'j1',
          kind: 'campus',
          title: '识别中',
          course_title: '数据结构',
          lecture_date: '2026-12-24',
          status: 'running',
          stage: '本机识别',
          stage_index: 3,
          stage_total: 7,
          done_blocks: 1,
          total_blocks: 10,
          elapsed_s: 10,
          eta_s: 90,
          model: 'Qwen3-ASR-1.7B · CUDA',
        },
      ],
    };

    const sample: HardwareSample = {
      ts: 1,
      gpu_util: 88,
      gpu_power_w: 150,
      vram_used_gb: 6,
      vram_total_gb: 12,
      ram_used_gb: 10,
      ram_total_gb: 32,
      cpu_util: 20,
      temp_c: 65,
    };

    const monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => ({
        ...baseQueue,
        jobs: [{ ...baseQueue.jobs[0], done_blocks: 2 }],
      })),
      fetchHardware: vi.fn(async () => sample),
      activeIntervalMs: 5000,
      hardwareIntervalMs: 1000,
    });

    const mounted = mount(
      <div>
        <Sibling />
        <QueueConsumer monitor={monitor} />
        <HardwareConsumer monitor={monitor} />
      </div>
    );
    roots.push(mounted);

    act(() => {
      monitor.applyQueue(baseQueue, { fromMutation: false });
    });

    siblingRenders = 0;
    queueRenders = 0;
    hwRenders = 0;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(hwRenders).toBe(1);
    expect(queueRenders).toBe(0);
    expect(siblingRenders).toBe(0);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(queueRenders).toBe(1);
    expect(siblingRenders).toBe(0);
    monitor.dispose();
  });

  it('shows 继续 button for persisted queued job when running=false and paused=false', () => {
    const onResume = vi.fn();
    const queue: QueueStatus = {
      running: false,
      busy: false,
      paused: false,
      pausing: false,
      ready: [],
      jobs: [
        {
          id: 'q-restart',
          kind: 'campus',
          title: '重启后排队课',
          course_title: '数据结构',
          lecture_date: '2026-12-24',
          status: 'queued',
          raw_status: 'queued',
          status_label: '排队中',
          stage: '等待识别',
          stage_index: 0,
          stage_total: 7,
          done_blocks: 0,
          total_blocks: 0,
          elapsed_s: null,
          eta_s: null,
          model: 'Qwen3-ASR-1.7B · CUDA',
        },
      ],
    };

    const mounted = mount(
      <RecognizeView
        queue={queue}
        primaryModelName="deepseek-reasoner"
        scanning={false}
        onScan={() => {}}
        onOpenCoursePicker={() => {}}
        onImportAudio={() => {}}
        onEnqueue={() => {}}
        onPause={() => {}}
        onResume={onResume}
        onOpenMaterials={() => {}}
      />
    );
    roots.push(mounted);

    const resumeBtn = Array.from(mounted.container.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === '继续'
    );
    expect(resumeBtn).toBeDefined();
    act(() => {
      resumeBtn!.click();
    });
    expect(onResume).toHaveBeenCalledTimes(1);
  });

  it('clears rendered scanned lectures immediately when monitor.invalidateReady() is called', () => {
    const monitor = new RecognitionMonitor({
      fetchStatus: vi.fn(async () => ({ jobs: [], paused: false, ready: [] })),
      fetchHardware: vi.fn(async () => null),
    });

    function ConnectedRecognize() {
      const q = useQueueSnapshot(monitor);
      return (
        <RecognizeView
          queue={q}
          primaryModelName="deepseek-reasoner"
          scanning={false}
          onScan={() => {}}
          onOpenCoursePicker={() => {}}
          onImportAudio={() => {}}
          onEnqueue={() => {}}
          onPause={() => {}}
          onResume={() => {}}
          onOpenMaterials={() => {}}
        />
      );
    }

    const mounted = mount(<ConnectedRecognize />);
    roots.push(mounted);

    act(() => {
      monitor.applyQueue(
        {
          jobs: [],
          running: false,
          busy: false,
          paused: false,
          ready: [
            {
              id: 'scan-1',
              course_id: '101',
              course_title: '数据结构',
              term: '2026–2027 秋季学期',
              title: '待失效课次',
              lecture_date: '2026-12-24',
            },
          ],
        },
        { fromMutation: true }
      );
    });
    expect(mounted.container.textContent).toContain('待失效课次');

    act(() => {
      monitor.invalidateReady();
    });
    expect(mounted.container.textContent).not.toContain('待失效课次');
    expect(mounted.container.textContent).toContain('暂无新发现的课程回放');
    monitor.dispose();
  });
});
