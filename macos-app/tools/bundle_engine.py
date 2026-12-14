"""Build a relocatable Apple Silicon runtime from a managed CPython and pinned wheels."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = 'https://media.githubusercontent.com/media/zackees/ffmpeg_bins/main/v8.0/darwin_arm64.zip'
DIGEST = 'b2da44a8169c4d09a97db996250690c3346f72e4795521d23d3dbb1e72421207'


def run(*args):
    subprocess.run(args, cwd=ROOT, check=True)


def main(target):
    python = Path(subprocess.check_output(['uv', 'python', 'find', '--managed-python', '3.12'],
                                          text=True).strip()).resolve()
    home = python.parents[1]
    build = ROOT/'macos-app/.build'
    build.mkdir(exist_ok=True)
    media = build/'ffmpeg-arm64.zip'
    if not media.exists() or hashlib.sha256(media.read_bytes()).hexdigest() != DIGEST:
        run('curl', '-fsSL', '--retry', '3', FFMPEG, '-o', media)
    if hashlib.sha256(media.read_bytes()).hexdigest() != DIGEST:
        raise ValueError('Unexpected FFmpeg archive')
    dest = target/'python'
    (dest/'bin').mkdir(parents=True)
    shutil.copy2(python, dest/'bin/python3')
    lib = dest/'lib/python3.12'
    shutil.copytree(home/'lib/python3.12', lib, ignore=shutil.ignore_patterns(
        '__pycache__', 'site-packages', 'idlelib', 'tkinter', '_tkinter*.so', 'test', 'config-3.12-*'))
    shutil.copy2(home/'lib/libpython3.12.dylib', dest/'lib')
    site = lib/'site-packages'
    # Select compatible wheels even on newer build hosts.
    os.environ['MACOSX_DEPLOYMENT_TARGET'] = '14.0'
    run('uv','pip','install','--python-platform','aarch64-apple-darwin','--no-config','--only-binary',':all:', '--link-mode','copy',
        '--python',python,'--target',site,'-c','requirements/constraints.txt',
        '-r','requirements/common.in','-r','requirements/local-mlx.in')
    if (site/'bin').is_dir():
        shutil.rmtree(site/'bin')
    with zipfile.ZipFile(media) as archive:
        for name in ('ffmpeg','ffprobe'):
            binary = dest/'bin'/name
            binary.write_bytes(archive.read('darwin_arm64/'+name))
            binary.chmod(0o755)
    source = target/'source'
    tracked = subprocess.check_output([
        'git', 'ls-files', '-z', '--', 'scripts', 'src', 'prompts',
        'assets/models/silero_vad.onnx', 'requirements*.txt'], cwd=ROOT)
    for name in tracked.decode().split('\0'):
        if name:
            (source/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT/name, source/name)
    (target/'MEDIA.txt').write_text(
        f'FFmpeg and ffprobe 7.0 (arm64)\n{FFMPEG}\nArchive SHA256 {DIGEST}\n'
        'https://ffmpeg.org/legal.html\n')
    revision = subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT)
    (source/'revision').write_bytes(revision)
    for binary in [*list((dest/'bin').iterdir()), *dest.rglob('*.so'), *dest.rglob('*.dylib')]:
        if not binary.is_symlink():
            run('codesign','--force','--sign','-',binary)
    test = 'import tokenizers,mlx.core,mlx_qwen3_asr,cryptography,sherpa_onnx,rapidocr_onnxruntime; from scripts.local_history import runtime; from src.ai import summarizer'
    subprocess.run([dest/'bin/python3','-B','-s','-c',test],cwd=source,check=True,
                   env={'HOME':os.environ['HOME'], 'PATH':'/usr/bin:/bin'})


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
