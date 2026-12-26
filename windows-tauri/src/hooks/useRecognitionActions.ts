import { useCallback, useRef, useState } from 'react';
import { errorMessage, isReviewBlockedError, native, rpc } from '../lib/ipc';
import type { RecognitionMonitor } from '../lib/recognitionMonitor';
import type { QueueStatus, ToastMessage } from '../lib/types';

export interface UseRecognitionActionsParams {
  monitor: RecognitionMonitor;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}

export function useRecognitionActions({ monitor, toast }: UseRecognitionActionsParams) {
  const [scanning, setScanning] = useState(false);
  const [blockedReviewIds, setBlockedReviewIds] = useState<string[] | null>(null);
  const scanInFlightRef = useRef(false);
  const blockedReviewIdsRef = useRef<string[] | null>(null);
  blockedReviewIdsRef.current = blockedReviewIds;

  const applyQueueResponse = useCallback(
    async (res: unknown, expectedEpoch?: number) => {
      if (res && typeof res === 'object' && Array.isArray((res as QueueStatus).jobs)) {
        monitor.applyQueue(res as QueueStatus, { fromMutation: true, expectedEpoch });
      } else {
        await monitor.refreshStatus();
      }
    },
    [monitor]
  );

  const scanQueue = useCallback(
    async (courseIds?: string[]): Promise<boolean> => {
      if (scanInFlightRef.current) return false;
      scanInFlightRef.current = true;
      setScanning(true);
      try {
        if (courseIds !== undefined) {
          await rpc.call('queue.scan', { course_ids: courseIds });
        } else {
          await rpc.call('queue.scan');
        }
        const epochAfterScan = monitor.getEpoch();
        const nextQueue = await rpc.call<QueueStatus>('status.get');
        await applyQueueResponse(nextQueue, epochAfterScan);
        toast(
          courseIds !== undefined ? `已扫描 ${courseIds.length} 门选定课程` : '已检查最新课程回放',
          'success'
        );
        return true;
      } catch (err) {
        toast(errorMessage(err), 'error');
        return false;
      } finally {
        scanInFlightRef.current = false;
        setScanning(false);
      }
    },
    [applyQueueResponse, monitor, toast]
  );

  const importAudio = useCallback(async () => {
    try {
      const files = await native.pickFiles({
        title: '选择本地音视频文件',
        extensions: ['wav', 'mp3', 'm4a', 'aac', 'flac', 'mp4', 'mkv'],
      });
      const path = files[0] || (rpc.mode === 'demo' ? 'demo-lecture.mp3' : '');
      if (!path) return;
      const res = await rpc.call('queue.enqueue_file', {
        path,
        title: path.split(/[\\/]/).pop() || '本地音频',
      });
      await applyQueueResponse(res);
      toast('已加入本地识别队列', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [applyQueueResponse, toast]);

  const enqueueLectures = useCallback(
    async (lectureIds: string[]) => {
      try {
        const res = await rpc.call('queue.enqueue', { lecture_ids: lectureIds });
        await applyQueueResponse(res);
        toast(`已将 ${lectureIds.length} 讲加入识别队列`, 'success');
      } catch (err) {
        toast(errorMessage(err), 'error');
      }
    },
    [applyQueueResponse, toast]
  );

  const pauseQueue = useCallback(async () => {
    try {
      const res = await rpc.call('queue.pause');
      await applyQueueResponse(res);
      toast('已请求在当前分块完成后暂停', 'info');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [applyQueueResponse, toast]);

  const resumeQueue = useCallback(async () => {
    try {
      const res = await rpc.call('queue.resume');
      await applyQueueResponse(res);
      toast('识别队列已继续', 'success');
    } catch (err) {
      if (isReviewBlockedError(err)) {
        const jobs = monitor.getQueue().jobs;
        const blocked = jobs.filter((j) => j.review_blocked).map((j) => j.id);
        setBlockedReviewIds(
          blocked.length > 0 ? blocked : jobs.filter((j) => j.status === 'failed').map((j) => j.id)
        );
      } else {
        toast(errorMessage(err), 'error');
      }
    }
  }, [applyQueueResponse, monitor, toast]);

  const confirmBlockedReview = useCallback(async () => {
    const ids = blockedReviewIdsRef.current;
    if (!ids) return;
    setBlockedReviewIds(null);
    try {
      const res = await rpc.call('queue.resume', { confirmed_review_ids: ids });
      await applyQueueResponse(res);
      toast('已确认并继续队列', 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  }, [applyQueueResponse, toast]);

  const dismissBlockedReview = useCallback(() => {
    setBlockedReviewIds(null);
  }, []);

  return {
    scanning,
    blockedReviewIds,
    applyQueueResponse,
    scanQueue,
    importAudio,
    enqueueLectures,
    pauseQueue,
    resumeQueue,
    confirmBlockedReview,
    dismissBlockedReview,
  };
}

export type RecognitionActions = ReturnType<typeof useRecognitionActions>;
