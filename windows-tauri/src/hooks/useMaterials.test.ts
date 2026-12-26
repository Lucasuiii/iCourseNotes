import { act } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { native, rpc } from '../lib/ipc';
import { mountHook } from './hookTestUtils';
import { useMaterials, type PolishParams } from './useMaterials';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const file = { id: 'pdf', name: 'a.pdf', path: 'a.pdf', digest: 'hash' };
const params: PolishParams = {
  courseId: '101', fileId: file.id, noteIds: ['a', 'b'], pageMode: 'manual',
  pageRange: '1-3', textOnly: true, instructions: '',
};

function setup() {
  const props = { ai: undefined, toast: vi.fn(), onGenerated: vi.fn(async () => {}) };
  const hook = mountHook(useMaterials, props);
  act(() => hook.current.setMaterials({ '101': [file] }));
  return { hook, ...props };
}

afterEach(() => { vi.restoreAllMocks(); });

it('keeps other courses when removing a PDF and rejects a stale selection', async () => {
  const { hook, toast, onGenerated } = setup();
  const call = vi.spyOn(rpc, 'call').mockResolvedValueOnce({ references: { '101': [file], '102': [file] } })
    .mockResolvedValueOnce({});
  vi.spyOn(native, 'pickFiles').mockResolvedValue([file.path]);
  await act(async () => { await hook.current.onAddPdf('102'); });
  await act(async () => { await hook.current.onRemovePdf('101', file.id); });
  expect(call.mock.calls).toEqual([
    ['materials.add', { course: '102', path: file.path }],
    ['materials.save', { course: '101', files: [] }],
  ]);
  expect(hook.current.materials).toEqual({ '101': [], '102': [file] });
  await hook.current.onPolish(params);
  expect(call).toHaveBeenCalledTimes(2);
  expect(toast).toHaveBeenCalledWith('未找到所选参考 PDF', 'error');
  expect(onGenerated).not.toHaveBeenCalled();
  hook.unmount();
});

it('refreshes only after all selected notes have been generated', async () => {
  const { hook, onGenerated, toast } = setup();
  const call = vi.spyOn(rpc, 'call').mockResolvedValue({});
  await hook.current.onPolish(params);
  expect(call.mock.calls).toEqual(params.noteIds.map((note_id) => ['materials.generate', {
    note_id, plan: {
      course: '101', file: { id: file.id, path: file.path, digest: file.digest },
      page_range: '1-3', textOnly: true, instructions: '', api: {},
    },
  }]));
  expect(onGenerated).toHaveBeenCalledWith(params.noteIds);
  expect(onGenerated.mock.invocationCallOrder[0]).toBeGreaterThan(call.mock.invocationCallOrder[1]);
  call.mockRejectedValueOnce(new Error('生成失败'));
  await hook.current.onPolish({ ...params, pageMode: 'auto' });
  expect(call).toHaveBeenCalledTimes(3);
  expect(call.mock.calls[2][1]).toMatchObject({ plan: { numbers: [] } });
  expect(onGenerated).toHaveBeenCalledTimes(1);
  expect(toast).toHaveBeenLastCalledWith('生成失败', 'error');
  hook.unmount();
});
