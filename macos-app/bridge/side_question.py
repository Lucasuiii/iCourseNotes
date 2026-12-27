"""Run side questions using the app's engine, including for older project workspaces."""
from functools import lru_cache
import json
import signal
import sys


def main():
    from notes_mcp import NotesRepository, bootstrap_bridge
    from agy_worker import prepare_routes
    persistent = sys.argv[1:] == ['--live-agent']
    workspace = bootstrap_bridge()
    workspace.ensure_active_source()
    prepare_routes('side_history', 'tavily_enrichment', 'side_context', 'codex_thread', 'side_question')
    from src.ai.side_context import ContextFull
    from src.ai.side_question import LiveAgent, LoginRequired, answer, emit

    # Share the stamp-validated payload cache, refreshing the catalog every turn.
    class QuestionRepository(NotesRepository):
        @staticmethod
        def reader_id(row):
            source, sid = row['note_id'].split(':', 1)
            prefix = {'data': 'd', 'local': 'l', 'archive': 'a', 'external': 'g'}
            return prefix[source] + str(row.get('sub_id') or sid)

        @lru_cache(maxsize=1)
        def catalog(self):
            return super().catalog()

    repo = QuestionRepository(workspace)
    try:
        if not persistent:
            request = json.load(sys.stdin)
            answer(repo, request['thread'], request['config'])
            return
        live = LiveAgent(persistent=True)
        try:
            for line in sys.stdin:
                signal.alarm(420)
                request = json.loads(line)
                repo.catalog.cache_clear()
                answer(repo, request['thread'], request['config'], live)
                signal.alarm(0)
        finally:
            live.close()
    except ContextFull:
        emit('error', '所选内容超过当前可用上下文，请减少引用或附加笔记后再试。')
    except LoginRequired:
        emit('error', '请先在终端登录 Claude Code，再重新生成。')


if __name__ == '__main__':
    def cancel(*_):
        raise SystemExit(1)
    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGALRM, cancel)
    signal.alarm(420)
    try:
        main()
    except Exception:
        print(json.dumps(dict(kind='error', text='未能完成提问，请检查笔记、模型、登录状态和额度。'), ensure_ascii=False), flush=True)
