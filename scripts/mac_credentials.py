"""Validate settings or import a legacy project over the Mac app's private pipes."""
import contextlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))

from src.runtime.local_setup import read_private_env, read_private_text, validate_input


def project_env(project):
    cfg = json.loads(read_private_text(project/'.local-history-refresh/settings.json'))
    env = {}
    for path in cfg['env_files']:
        env.update(read_private_env(path))
    return env


def active_project(engine):
    runtime = (engine/'work/local-runtime').resolve(strict=True)
    active = json.loads((runtime/'active-source.json').read_text())
    project = Path(active['path']).resolve(strict=True)
    project.relative_to(runtime)
    return project


def project_otp(engine, student, *, reveal):
    """Return only availability until the user chooses import. Recheck on every call."""
    if not student or not student.isascii() or not student.isdigit():
        return {}
    env = project_env(active_project(engine))
    ids = {env[key].strip() for key in ('STUID', 'StuId') if env.get(key)}
    if ids != {student}:
        return {}
    otp = validate_input({'UIS_OTP_SECRET': env.get('UIS_OTP_SECRET', '')})
    if not otp:
        return {}
    return otp if reveal else {'status': 'available'}


def campus_fields(env):
    return {'STUID': env.get('STUID', env.get('StuId', '')),
            'UISPSW': env.get('UISPSW', env.get('UISPsw', '')),
            'UIS_OTP_SECRET': env.get('UIS_OTP_SECRET', '')}


def credentials(draft, project=None):
    if project is not None:
        env = project_env(project)
        draft = dict(campus_fields(env), DEEPSEEK_API_KEY=env.get('DEEPSEEK_API_KEY', ''))
    if draft.keys() - {'STUID', 'UISPSW', 'UIS_OTP_SECRET', 'DEEPSEEK_API_KEY'}:
        raise ValueError('invalid_fields')
    result = validate_input(draft)
    if bool(result.get('STUID')) != bool(result.get('UISPSW')) or ('UIS_OTP_SECRET' in result and 'STUID' not in result):
        raise ValueError('incomplete_login')
    return result


if __name__ == '__main__':
    import os
    import stat
    if not all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1)):
        sys.exit(1)
    request = {}
    try:
        request = json.load(sys.stdin)
        with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink):
            if 'listModels' in request:
                from src.ai.desktop_api import models
                try:
                    result = {'models': json.dumps(models(request['listModels']))}
                except RuntimeError as error:
                    result = {'status': 'rejected' if str(error) in ('HTTP 401', 'HTTP 403') else 'unavailable'}
                except Exception:
                    result = {'status': 'unavailable'}
            elif request.get('projectCampus'):
                env = project_env(active_project(Path(request['projectCampus'])))
                result = credentials(campus_fields(env))
            elif request.get('projectOTP') in ('detect', 'import'):
                result = project_otp(Path(request['engine']), request['student'],
                                     reveal=request['projectOTP'] == 'import')
            else:
                result = credentials(request['values'], ROOT if request['import'] else None)
            if request.get('check'):
                from src.runtime.desktop_checks import check_campus, check_deepseek
                if request['check'] == 'courses':
                    from src.api.personal_courses import my_courses
                    rows = []
                    def collect(vpn):
                        rows.extend(my_courses(vpn, request.get('term', 0)))
                    code = check_campus(result, on_verified=collect)
                    result = {'status': code, 'courses': json.dumps(rows, ensure_ascii=False)}
                else:
                    code = (check_campus(result) if request['check'] == 'campus'
                        else check_deepseek(result.get('DEEPSEEK_API_KEY', '')))
                    result = {'status': code}
    except ValueError as error:
        if error.args == ('invalid_otp_seed',) and request.get('check') in ('campus', 'courses'):
            result = {'status': 'otp_invalid'}
        else:
            sys.exit(1 if request.get('import', True) or request.get('check') == 'courses' else 2)
    except Exception:
        sys.exit(1)
    json.dump(result, sys.stdout)
