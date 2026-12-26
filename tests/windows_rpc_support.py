from pathlib import Path
import types
import unittest

from windows_app import rpc
from windows_app.settings import ClientError


class FakeController:
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.closed = False
        self.calls: list[tuple] = []
        self.materials = types.SimpleNamespace(
            references=lambda: {'101': [{'id': 'f1', 'path': '/tmp/a.pdf', 'digest': 'abc'}]},
            save=lambda course, files: self.calls.append(('materials.save', course, files)),
            generate=lambda ctrl, note_id, plan: self.calls.append(('materials.generate', note_id, plan)),
            restore=lambda note_id: self.calls.append(('materials.restore', note_id)),
        )

    def close(self):
        self.closed = True

    def status(self):
        return {'jobs': [], 'paused': False, 'ready': []}

    def hardware_sample(self):
        return {'gpu_util': 42, 'power_w': 115.0}

    def list_notes(self):
        return [{'id': 'n1', 'course_title': '数据结构', 'title': '图与网络流'}]

    def read_note(self, note_id):
        if note_id == 'missing':
            raise ClientError('未找到该笔记。')
        if note_id == 'boom':
            raise RuntimeError('secret-token-should-not-leak')
        return {'id': note_id, 'summary': '# Hello'}

    def display_note(self, note_id):
        return self.read_note(note_id)

    def resume(self, confirmed=None):
        if not confirmed:
            raise ClientError('SummaryReviewBlocked: 请确认')
        return {'ok': True}


class RpcTestCase(unittest.TestCase):
    def _make_server(self, tmpdir: str):
        return rpc.RpcServer(FakeController, Path(tmpdir), max_workers=4)
