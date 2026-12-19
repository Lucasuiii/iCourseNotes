"""Read a catalog over private pipes, independent of the selected project revision."""
import json
from pathlib import Path
import sys


def main():
    bundled = Path(__file__).resolve().parents[1] / 'engine/source'
    sys.path.insert(0, str(bundled if bundled.is_dir() else Path(__file__).resolve().parents[2]))
    from src.ai import cli_provider, desktop_api
    service = json.load(sys.stdin)
    try:
        kind = service['kind']
        if kind in cli_provider.KINDS:
            models = cli_provider.catalog(kind)
        else:
            models = desktop_api.model_catalog(service)
        return dict(models=models)
    except RuntimeError as exc:
        if str(exc) in ('HTTP 401', 'HTTP 403'):
            return dict(message='密钥被拒绝，请检查服务与密钥。')
        return dict(message='无法读取模型目录，请检查 CLI 安装与登录。' if kind in cli_provider.KINDS
                    else '服务未返回可用模型，请检查权限或手动输入模型 ID。')
    except Exception:
        return dict(message='模型刷新失败，请检查连接与服务配置。')


if __name__ == '__main__':
    print(json.dumps(main()))
