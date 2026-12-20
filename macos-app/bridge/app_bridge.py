"""Bridge between the macOS app and the existing local recognition backend.

Every command prints exactly one JSON object on stdout.  Secrets, signed media
URLs, campus responses and private logs are never printed: failures expose only
an exception type name.  The bridge reuses the protected runtime (active source,
shared Python environment, wrapper templates, encrypted Store) and never edits
existing control files except the app-owned markers it creates.
"""
import argparse
import json
import os
from pathlib import Path
import sys

# Existing publisher templates load this entry point by file path.
here = str(Path(__file__).resolve().parent)
if here not in sys.path:
    sys.path.insert(0, here)

# Load the shared engine from the active source before command modules import
# stage/progress contracts.  Installed projects keep their source elsewhere.
def _add_engine_source():
    candidates = [Path(os.environ.get('ICOURSE_PROJECT_ROOT') or Path(here).parents[2])]
    if os.environ.get('ICOURSE_ENGINE_ROOT'):
        candidates.append(Path(os.environ['ICOURSE_ENGINE_ROOT']))
    candidates.append(Path(here).parents[1] / 'engine/source')
    for base in list(candidates):
        try:
            info = json.loads((base/'work/local-runtime/active-source.json').read_text())
            if isinstance(info, dict) and info.get('path'):
                candidates.append(Path(info['path']))
        except (OSError, ValueError):
            pass
        candidates.extend((base/'source', base/'engine/source'))
    for candidate in candidates:
        if (candidate/'src/engine/stages.py').is_file() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))

_add_engine_source()

from bridge_runtime import Workspace, Refused
import bridge_annotations
import bridge_cloud
import bridge_external
import bridge_mcp
import bridge_notes
import bridge_prompts
import bridge_publish
import bridge_review
import bridge_queue
import bridge_handouts


def apply_summary_formatting(*args):
    return bridge_notes.apply_summary_formatting(Workspace(), *args)


def apply_editorial_revision(*args):
    return bridge_notes.apply_editorial_revision(Workspace(), *args)


COMMANDS = {
    'agy-models': bridge_handouts.cmd_models,
    'handout': bridge_handouts.cmd_handout,
    'status': bridge_queue.cmd_status,
    'scan': bridge_queue.cmd_scan,
    'inventory': bridge_queue.cmd_inventory,
    'start': bridge_queue.cmd_start,
    'pause': bridge_queue.cmd_pause,
    'edit-queue': bridge_queue.edit_queue,
    'resume': bridge_queue.cmd_resume,
    'publish-claims': bridge_queue.cmd_publish_claims,
    'notes-sync': bridge_notes.cmd_notes_sync,
    'notes-list': bridge_notes.cmd_notes_list,
    'note': bridge_notes.cmd_note,
    'notes-import': bridge_notes.cmd_notes_import,
    'notes-search-corpus': bridge_notes.cmd_notes_search_corpus,
    'import-external-summary': bridge_external.cmd_import_external_summary,
    'generate-agy-summary': bridge_external.cmd_generate_agy_summary,
    'review-list': bridge_review.cmd_review_list,
    'reprocess': bridge_review.cmd_reprocess,
    'approve': bridge_publish.cmd_approve,
    'unapprove': bridge_publish.cmd_unapprove,
    'push': bridge_publish.cmd_push,
    'remote': bridge_publish.cmd_remote,
    'compare': bridge_publish.cmd_compare,
    'keep-remote': bridge_publish.cmd_keep_remote,
    'push-many': bridge_publish.cmd_push_many,
    'push-batch-status': bridge_publish.cmd_push_batch_status,
    'cloud': bridge_cloud.cmd_cloud,
    'github-profile': bridge_cloud.cmd_profile,
    'mcp-status': bridge_mcp.cmd_mcp_status,
    'mcp-install': bridge_mcp.cmd_mcp_install,
    'mcp-uninstall': bridge_mcp.cmd_mcp_uninstall,
    'annotations-list': bridge_annotations.cmd_annotations_list,
    'annotations-upsert': bridge_annotations.cmd_annotations_upsert,
    'annotations-delete': bridge_annotations.cmd_annotations_delete,
    'summary-prompts-get': bridge_prompts.cmd_summary_prompts_get,
    'summary-prompts-save': bridge_prompts.cmd_summary_prompts_save,
}


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='command', required=True)
    s = sub.add_parser('status'); s.add_argument('--queue'); s.add_argument('--limit', type=int, default=6)
    s.add_argument('--history-sub'); s.add_argument('--decrypt-all', action='store_true')
    s = sub.add_parser('scan'); s.add_argument('--course-ids'); s.add_argument('--timeout', type=int, default=900)
    s = sub.add_parser('inventory'); s.add_argument('--control')
    s = sub.add_parser('start'); s.add_argument('--control', required=True); s.add_argument('--sub-ids', required=True)
    s.add_argument('--handouts', action='store_true')
    provider = s.add_mutually_exclusive_group()
    provider.add_argument('--deepseek', action='store_true')
    provider.add_argument('--agy-model')
    s = sub.add_parser('pause'); s.add_argument('--control', required=True); s.add_argument('--force', action='store_true')
    s.add_argument('--after-current', action='store_true')
    s = sub.add_parser('edit-queue')
    s.add_argument('--control', required=True)
    s.add_argument('--sub-id', required=True)
    s.add_argument('--action', choices=['first','cancel'], required=True)
    s = sub.add_parser('resume'); s.add_argument('--only'); s.add_argument('--control', required=True); s.add_argument('--retry-failed', action='store_true'); s.add_argument('--confirm-review-retry', action='store_true')
    s = sub.add_parser('publish-claims'); s.add_argument('--control', required=True)
    sync = sub.add_parser('notes-sync')
    sync.add_argument('--annotations', action='store_true')
    sync.add_argument('--share-titles', action='store_true')
    sync.add_argument('--update-shared-titles', action='store_true')
    sub.add_parser('notes-list'); sub.add_parser('notes-search-corpus')
    s = sub.add_parser('notes-import'); s.add_argument('--manifest', required=True)
    s = sub.add_parser('import-external-summary'); s.add_argument('--control', required=True)
    s.add_argument('--ready', action='store_true')
    s = sub.add_parser('generate-agy-summary'); s.add_argument('--control', required=True)
    s.add_argument('--model', required=True)
    s = sub.add_parser('note'); s.add_argument('--sub-id'); s.add_argument('--control')
    s.add_argument('--external', action='store_true')
    sub.add_parser('review-list')
    s = sub.add_parser('reprocess')
    s.add_argument('--control', required=True); s.add_argument('--version', required=True)
    s.add_argument('--stage', required=True, choices=['summary', 'figures', 'review'])
    s.add_argument('--agy-model'); s.add_argument('--deepseek', action='store_true')
    s = sub.add_parser('approve'); s.add_argument('--control', required=True); s.add_argument('--summary-sha256', required=True)
    s.add_argument('--version'); s.add_argument('--checks'); s.add_argument('--confirm', action='store_true'); s.add_argument('--notes')
    s = sub.add_parser('unapprove'); s.add_argument('--control', required=True)
    s = sub.add_parser('push'); s.add_argument('--control', required=True); s.add_argument('--email', action='store_true')
    s.add_argument('--dry-run', action='store_true'); s.add_argument('--overwrite-remote'); s.add_argument('--expected-summary')
    s = sub.add_parser('push-many'); s.add_argument('--items', required=True); s.add_argument('--email', action='store_true')
    sub.add_parser('push-batch-status')
    s = sub.add_parser('compare'); s.add_argument('--control', required=True)
    s = sub.add_parser('keep-remote'); s.add_argument('--control', required=True)
    sub.add_parser('remote'); sub.add_parser('cloud')
    sub.add_parser('github-profile')
    sub.add_parser('mcp-status')
    s = sub.add_parser('mcp-install'); s.add_argument('--agent', default='all')
    s = sub.add_parser('mcp-uninstall'); s.add_argument('--agent', default='all')
    s = sub.add_parser('annotations-list')
    s.add_argument('--lecture-key'); s.add_argument('--course'); s.add_argument('--tag')
    s.add_argument('--unresolved-only', action='store_true')
    sub.add_parser('annotations-upsert')
    s = sub.add_parser('annotations-delete'); s.add_argument('--id', required=True)
    sub.add_parser('summary-prompts-get')
    sub.add_parser('summary-prompts-save')
    sub.add_parser('agy-models')
    s = sub.add_parser('handout')
    s.add_argument('action', choices=['generate', 'automatic', 'undo'])
    s.add_argument('--control')
    s.add_argument('--sub-id')
    s.add_argument('--external', action='store_true')
    args = p.parse_args()
    routes = os.environ.pop('ICOURSE_AI_ROUTES', None)
    try:
        handout_api = os.environ.pop('ICOURSE_HANDOUT_API', None)
        workspace = Workspace()
        workspace.interactive_handout = args.command == 'handout' and args.action == 'generate'
        if handout_api and args.command in ('handout', 'start', 'resume'):
            workspace.handout_api = json.loads(handout_api)
        if routes and args.command in ('start', 'resume', 'reprocess'):
            workspace.ENV['ICOURSE_AI_ROUTES'] = routes
        if workspace.PERSONAL and args.command not in {
            'status', 'scan', 'inventory', 'start', 'pause', 'resume', 'edit-queue', 'notes-list', 'note',
            'notes-import', 'notes-search-corpus', 'import-external-summary', 'generate-agy-summary',
            'annotations-list', 'annotations-upsert', 'annotations-delete',
            'summary-prompts-get', 'summary-prompts-save', 'handout', 'agy-models',
        }:
            raise Refused('个人工作区不连接 GitHub，也不发布笔记。')
        COMMANDS[args.command](workspace, args)
    except Refused as e:
        Workspace.out({'ok': False, 'message': str(e)})
    except Exception as e:
        # Only the type is shown: upstream messages can carry URLs or credentials.
        Workspace.out({'ok': False, 'error_type': type(e).__name__})


if __name__ == '__main__':
    main()
