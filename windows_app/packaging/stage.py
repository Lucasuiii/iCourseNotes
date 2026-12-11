"""Stage a relocatable Windows Python runtime and the application sources."""
import os
from pathlib import Path
import shutil
import sys
import sysconfig

root = Path(__file__).resolve().parents[2]
stage = Path(sys.argv[1]).resolve()
if os.name != 'nt' or sys.version_info[:2] != (3, 12):
    raise SystemExit('Build requires 64-bit Windows and Python 3.12')
if sys.maxsize < 2**32:
    raise SystemExit('Build requires 64-bit Python')
if stage.exists():
    raise SystemExit('Staging directory already exists')
stage.mkdir(parents=True)
runtime = stage/'runtime'
runtime.mkdir()
base = Path(sys.base_prefix)
ignore = shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo', 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'site-packages')
shutil.copytree(base/'Lib', runtime/'Lib', ignore=ignore)
shutil.copytree(base/'DLLs', runtime/'DLLs')
for pattern in ('python.exe', 'pythonw.exe', 'python3.dll', 'python312.dll', 'vcruntime*.dll'):
    for file in base.glob(pattern):
        shutil.copy2(file, runtime/file.name)
site = Path(sysconfig.get_paths()['purelib'])
shutil.copytree(site, runtime/'Lib/site-packages', ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
# A ._pth file isolates the application from user Python/PYTHONPATH and keeps
# all paths relative to the installed runtime after relocation.
(runtime/'python312._pth').write_text('..\nLib\nDLLs\nLib/site-packages\nimport site\n', encoding='utf-8')
for dirname in ('windows_app', 'src', 'scripts', 'prompts', 'frontend', 'requirements'):
    shutil.copytree(root/dirname, stage/dirname, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo', 'packaging', '.env*', '*.enc', '*.db', '*.log'))
glossary = root/'prompts/course_glossary.enc'
if glossary.is_file():
    shutil.copy2(glossary, stage/'prompts'/glossary.name)
shutil.copytree(root/'assets/models', stage/'assets/models')
shutil.copytree(root/'macos-app/web', stage/'macos-app/web')
for source in [root/'LICENSE', root/'main.py', root/'local-history.command', *root.glob('requirements*.txt')]:
    shutil.copy2(source, stage/source.name)
# pywin32 loads these DLLs from the application directory in isolated Python.
pywin = runtime/'Lib/site-packages/pywin32_system32'
if pywin.exists():
    for dll in pywin.glob('*.dll'):
        shutil.copy2(dll, runtime/dll.name)
print('Staged:', stage)
