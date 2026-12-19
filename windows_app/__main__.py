import argparse
import os
import json
from pathlib import Path

from windows_app.settings import ClientError, Settings, default_workspace, diagnostic


def main():
    parser = argparse.ArgumentParser(description='iCourseNotes Windows')
    parser.add_argument('--workspace', type=Path, default=default_workspace())
    parser.add_argument('--doctor', action='store_true', help='检查本机依赖与 CUDA，输出 JSON')
    args = parser.parse_args()
    if args.workspace.resolve().parent == (default_workspace()/'Accounts').resolve():
        os.environ['ICOURSE_SUMMARY_PROMPTS_FILE'] = str(args.workspace/'summary-prompts.json')
    if args.doctor:
        settings = Settings(args.workspace).load()
        print(json.dumps(diagnostic(settings['values'], ai=settings.get('ai')), ensure_ascii=True))
        return 0
    from windows_app.controller import Controller
    from windows_app.ui import run
    try:
        controller = Controller(args.workspace)
    except ClientError as error:
        parser.exit(1, str(error)+'\n')
    try:
        return run(controller)
    finally:
        controller.close()


if __name__ == '__main__':
    raise SystemExit(main())
