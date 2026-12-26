import { useState } from 'react';
import { resolveHandoutDestination } from '../lib/aiContract';
import { errorMessage, native, rpc } from '../lib/ipc';
import type { AISettings, MaterialFile, ToastMessage } from '../lib/types';

export interface PolishParams {
  courseId: string;
  fileId: string;
  noteIds: string[];
  pageMode: 'auto' | 'manual';
  pageRange: string;
  textOnly: boolean;
  instructions: string;
}

export function useMaterials({
  ai,
  onGenerated,
  toast,
}: {
  ai: AISettings | undefined;
  onGenerated: (ids: string[]) => Promise<void>;
  toast: (text: string, kind?: ToastMessage['kind']) => void;
}) {
  const [materials, setMaterials] = useState<Record<string, MaterialFile[]>>({});

  const onAddPdf = async (cid: string) => {
    try {
      const files = await native.pickFiles({ title: '选择课程参考 PDF', extensions: ['pdf'] });
      const existing = materials[cid] || [];
      const filePath = files[0] || (rpc.mode === 'demo' ? `示例讲义-${existing.length + 1}.pdf` : '');
      if (!filePath) return;
      const res = await rpc.call<{ references: Record<string, MaterialFile[]>; added?: boolean }>('materials.add', {
        course: cid,
        path: filePath,
      });
      if (res.references) setMaterials(res.references);
      toast(res.added === false ? '该 PDF 已在课程资料列表中' : '已添加课程 PDF 引用', res.added === false ? 'info' : 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  };

  const onRemovePdf = async (cid: string, fileId: string) => {
    try {
      const next = (materials[cid] || []).filter((f) => f.id !== fileId);
      const res = await rpc.call<{ references: Record<string, MaterialFile[]> }>('materials.save', {
        course: cid,
        files: next,
      });
      setMaterials((prev) => res.references || { ...prev, [cid]: next });
      toast('已移除 PDF 引用', 'info');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  };

  const onPolish = async (params: PolishParams) => {
    const refFile = (materials[params.courseId] || []).find((f) => f.id === params.fileId);
    if (!refFile) {
      toast('未找到所选参考 PDF', 'error');
      return;
    }
    try {
      const handoutApi = resolveHandoutDestination(ai);
      const plan = {
        course: params.courseId,
        file: { id: refFile.id, path: refFile.path, digest: refFile.digest },
        ...(params.pageMode === 'manual' ? { page_range: params.pageRange } : { numbers: [] }),
        textOnly: params.textOnly,
        instructions: params.instructions,
        api: handoutApi || {},
      };
      for (const nid of params.noteIds) {
        await rpc.call('materials.generate', { note_id: nid, plan });
      }
      await onGenerated(params.noteIds);
      toast(`已为 ${params.noteIds.length} 讲生成讲义补充版本`, 'success');
    } catch (err) {
      toast(errorMessage(err), 'error');
    }
  };

  return { materials, setMaterials, onAddPdf, onRemovePdf, onPolish };
}
