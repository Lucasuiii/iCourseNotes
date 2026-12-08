"""Credential field rules shared by desktop setup and the local runtime."""
import base64
import binascii
import json
from pathlib import Path
import re
import shlex


TEXT_PROVIDER_KEYS = ('DEEPSEEK_API_KEY', 'GEMINI_API_KEY', 'DASHSCOPE_API_KEY')
ENV_FIELDS = ('STUID', 'UISPSW', 'UIS_OTP_SECRET', 'COURSE_IDS', 'GH_TOKEN', *TEXT_PROVIDER_KEYS,
              'AGY_MODEL', 'TAVILY_API_KEY', 'DOUBAO_ASR_API_KEY', 'SMTP_EMAIL', 'SMTP_PASSWORD', 'RECEIVER_EMAILS')
DATABASE_KEY = 'DB_ENCRYPTION_KEY'
MODEL_PATHS = ('model', 'vad_model')
LOCAL_RECOGNITION_PACKAGES = ('requests', 'Crypto', 'numpy', 'openai', 'PIL', 'markdown', 'psutil',
                              'rapidocr_onnxruntime', 'imagehash', 'cryptography', 'sherpa_onnx', 'mlx', 'mlx_qwen3_asr')


def read_private_text(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError('Expected a private regular file (chmod 600)')
    return path.read_text(encoding='utf-8')


def read_private_env(path):
    """Parse literal dotenv assignments without executing shell or printing values."""
    return parse_env(read_private_text(path))


def parse_env(text):
    """Read dotenv text literally, including values containing shell metacharacters."""
    values = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:]
        name, separator, value = line.partition('=')
        if not separator or not re.fullmatch('[A-Za-z_][A-Za-z0-9_]*', name):
            raise ValueError(f'Invalid environment assignment at line {number}')
        if value.startswith('"'):
            value = json.loads(value)
        elif value.startswith("'"):
            parts = shlex.split(value)
            if len(parts) != 1:
                raise ValueError(f'Invalid quoted value at line {number}')
            value = parts[0]
        if not isinstance(value, str) or any(c in value for c in ('\0', '\n', '\r')):
            raise ValueError(f'Invalid environment value at line {number}')
        values[name] = value
    return values


def configured_fields(env, database_key):
    values = dict(env, STUID=env.get('STUID', env.get('StuId', '')),
                  UISPSW=env.get('UISPSW', env.get('UISPsw', '')))
    result = [name for name in ENV_FIELDS if values.get(name, '').strip()]
    if len(database_key) >= 32:
        result.append(DATABASE_KEY)
    return result


def validate_input(payload):
    if not isinstance(payload, dict) or payload.keys() - {*ENV_FIELDS, *MODEL_PATHS, DATABASE_KEY, 'DOUBAO_ASR_ENABLED', 'AGY_ENABLED'}:
        raise ValueError('invalid_fields')
    values = {}
    for name, value in payload.items():
        if name in ('DOUBAO_ASR_ENABLED', 'AGY_ENABLED') and type(value) is bool:
            values[name] = 'true' if value else 'false'
            continue
        if (name in ('DOUBAO_ASR_ENABLED', 'AGY_ENABLED') or not isinstance(value, str)
                or len(value) > 4096 or any(c in value for c in ('\0', '\n', '\r'))):
            raise ValueError('invalid_fields')
        if value.strip():
            values[name] = value if name == 'UISPSW' else value.strip()
    if 'AGY_MODEL' in values:
        from src.ai.agy_provider import AGY_MODEL_PATTERN
        if not AGY_MODEL_PATTERN.fullmatch(values['AGY_MODEL']):
            raise ValueError('invalid_agy_model')
    if DATABASE_KEY in values and len(values[DATABASE_KEY]) < 32:
        raise ValueError('database_key_too_short')
    if 'COURSE_IDS' in values:
        courses = [course.strip() for course in values['COURSE_IDS'].split(',')]
        if not all(re.fullmatch(r'[0-9]{1,12}', course) for course in courses):
            raise ValueError('invalid_courses')
        values['COURSE_IDS'] = ','.join(dict.fromkeys(courses))
    if 'UIS_OTP_SECRET' in values:
        seed = re.sub(r'[\s-]', '', values['UIS_OTP_SECRET']).upper().rstrip('=')
        try:
            if not base64.b32decode(seed + '=' * (-len(seed) % 8)):
                raise ValueError
        except (binascii.Error, ValueError):
            raise ValueError('invalid_otp_seed') from None
        values['UIS_OTP_SECRET'] = seed
    return values
