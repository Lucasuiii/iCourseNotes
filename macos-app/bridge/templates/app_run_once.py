"""One local lecture launched by the macOS app: checkpointed ASR, safe pause and resume.

Derived from local-runtime/templates/run_once.py.  Differences: a paused backend
run is recorded as `paused` (not `failed`), and `--resume` continues the same
frozen plan with the identical command line the backend requires.
"""
import os,sys,json,subprocess,time,threading,sqlite3,contextlib,shutil
from pathlib import Path
os.umask(0o077);ROOT=Path(__file__).resolve().parent;REPO=ROOT/'repo';BASE=ROOT.parents[1]
handout_api=os.environ.pop('ICOURSE_HANDOUT_API',None)
personal=os.environ.get('ICOURSE_PERSONAL')=='1'
PY=Path(sys.executable) if personal else ROOT.parent/'qwen-local-asr-test-env/bin/python'
sys.path.insert(0,str(REPO))
from scripts.local_history.storage import Store,atomic
if personal:key=os.environ['DB_ENCRYPTION_KEY']
else:
 cfg=json.loads((REPO/'.local-history-refresh/settings.json').read_text());key=Path(cfg['key_file']).read_text().strip()
STORE=Store(ROOT/'lecture-@@SUB_ID@@',key);OUT=BASE/'outputs/@@RUN_NAME@@';OUT.mkdir(parents=True,exist_ok=True,mode=0o700)
TAG='@@COURSE_ID@@-@@SUB_ID@@'
RESUME='--resume' in sys.argv;RETRY='--retry-failed' in sys.argv;CONFIRM_REVIEW='--confirm-review-retry' in sys.argv
SUMMARY_ONLY='--summary-only' in sys.argv
selection=json.loads((ROOT/'selection.json').read_text())
TRANSCRIPT_ONLY=selection.get('transcript_only',False)
AGY_MODEL=selection.get('agy_model')
previous=json.loads((ROOT/'execution-status.json').read_text()) if (ROOT/'execution-status.json').exists() else {}
state={'status':'starting','phase':'acquisition','course_id':'@@COURSE_ID@@','sub_id':'@@SUB_ID@@','date':'@@DAY@@','pid':os.getpid(),'publication_authorized':False,'email_authorized':False,'preserve_transcripts':True,'launched_by':'local-app'}
if TRANSCRIPT_ONLY:state['transcript_only']=True
if SUMMARY_ONLY:
 assert AGY_MODEL and (previous.get('status')=='transcript_ready' or
                       previous.get('phase')=='agy_summary'), 'Gemini requires a finished transcript'
 state.update(previous,pid=os.getpid())
elif RESUME:
 assert previous.get('status') in ('paused','failed'),'Only paused or failed lectures resume'
 assert previous.get('status')=='paused' or RETRY,'Failed lectures need explicit retry'
 attempt=int(previous.get('resume_attempt',0))+1
 state.update(authorized_resume=True,resume_attempt=attempt,previous_status=previous.get('status'),previous_error_type=previous.get('error_type'))
 marker=ROOT/f'app-resume-{attempt}-started.json'
else:
 marker=ROOT/'execution-started.json'
def save(**v):state.update(v,updated=time.time());atomic(ROOT/'execution-status.json',json.dumps(state,ensure_ascii=False,indent=2).encode())


def run_agy_summary():
 save(status='running',phase='agy_summary',worker_pid=None,error_type=None,summary_error=None)
 bridge=os.environ.get('ICOURSE_APP_BRIDGE') or str(BASE/'local-app/bridge/app_bridge.py')
 try:
  result=subprocess.run([str(PY),bridge,'generate-agy-summary','--control',str(ROOT),'--model',AGY_MODEL],
                        cwd=BASE,env=dict(os.environ,ICOURSE_PROJECT_ROOT=str(BASE)),
                        capture_output=True,check=True)
  delivery=json.loads(result.stdout)
  if not delivery.get('ok') or not delivery.get('summary_version'):
   save(status='failed',error_type='AntigravitySummaryFailed',
        summary_error=delivery.get('message') or 'Gemini 成稿或本地导入失败，转录已保留')
   return 1
 except (OSError,subprocess.CalledProcessError,ValueError):
  save(status='failed',error_type='AntigravityBridgeFailed',summary_error='无法完成 Gemini 成稿，转录已保留')
  return 1
 save(status='completed',summary_version=delivery['summary_version'])
 return 0


if SUMMARY_ONLY:
 sys.exit(run_agy_summary())

initial_blocks=len(STORE.read(TAG+'.enc').get('rows',[])) if STORE.exists(TAG+'.enc') else 0
with marker.open('x') as f:json.dump({'initial_blocks':initial_blocks,'pid':os.getpid(),'started':time.time(),'single_attempt':True,'resume':RESUME,'retry_failed':RETRY},f)
env=dict(os.environ,DYLD_FALLBACK_LIBRARY_PATH='/opt/homebrew/lib',PYTHONUNBUFFERED='1',OMP_NUM_THREADS='4',OPENBLAS_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='4')
manifest=STORE.read('manifest.enc')
cmd=[str(PY),'-m','scripts.local_history_refresh','--env-file',str(ROOT/'queue.env'),'--run-dir',str(STORE.root),'--campus-mode',manifest.get('campus_access','auto'),'--automatic-terms','--mlx-batch-size',str(manifest['mlx_batch_size']),'--review-scope','theory']
if selection.get('agy_summary_model') or selection.get('agent_routes'):
 cmd[1:1]=[str(Path(os.environ['ICOURSE_APP_BRIDGE']).with_name('agy_worker.py')),selection.get('agy_summary_model') or '--routes']
if TRANSCRIPT_ONLY:cmd.append('--transcript-only')
stop=threading.Event()
os.environ.pop('ICOURSE_AI_ROUTES',None)
def monitor():
 with (ROOT/'performance.jsonl').open('a') as log:
  while not stop.is_set():
   try:
    saved=STORE.read(TAG+'.enc') if STORE.exists(TAG+'.enc') else {}
    raw=json.loads(subprocess.check_output(['/opt/homebrew/bin/macmon','pipe','-s','1','-i','500'],timeout=5))
    point={'time':time.time(),'stage':saved.get('stage',state['phase']),'saved_blocks':len(saved.get('rows',[])),'planned_blocks':len(saved.get('spec',{}).get('plan',{}).get('blocks',[])),'gpu_active_percent':raw['gpu_active_ratio']*100,'system_watts':raw['sys_power'],'gpu_watts':raw['gpu_power'],'ram_gib':raw['memory']['ram_usage']/2**30,'swap_gib':raw['memory']['swap_usage']/2**30}
    atomic(ROOT/'performance-latest.json',json.dumps(point).encode());log.write(json.dumps(point)+'\n');log.flush()
   except Exception as e:atomic(ROOT/'performance-error.json',json.dumps({'error_type':type(e).__name__}).encode())
   stop.wait(20)
def invoke(args,log):
 with (ROOT/log).open('ab') as f:
  child=subprocess.Popen(args,cwd=REPO,env=env,stdout=f,stderr=subprocess.STDOUT);save(worker_pid=child.pid)
  return child.wait()
def export_transcripts():
 checkpoint=STORE.read(TAG+'.enc') if STORE.exists(TAG+'.enc') else {}
 rows=checkpoint.get('final_rows',checkpoint.get('rows',[]))
 if rows:atomic(OUT/'asr-transcript.md',('# 本地 ASR 完整转录\n\n'+''.join(f"## 块 {r['chunk_id']+1} · {r['start']:.3f}–{r['end']:.3f} 秒\n\n{r['text']}\n\n" for r in rows)).encode())
 path=STORE.root/TAG/'candidate.db'
 if not TRANSCRIPT_ONLY and path.exists():
  with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
   row=c.execute('select transcript from lectures where sub_id=?',('@@SUB_ID@@',)).fetchone()
   if row and row[0]:atomic(OUT/'transcript.md',('# 课堂整理转录\n\n'+row[0]+'\n').encode())
 return checkpoint
def timestamp(ms):
 seconds, millis=divmod(ms,1000)
 minutes, seconds=divmod(seconds,60)
 hours, minutes=divmod(minutes,60)
 return f'{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}'
def export_recognized_transcript(checkpoint):
 segments=checkpoint['transcript_segments']
 if not segments or not any(segment['text'].strip() for segment in segments):
  raise ValueError('No transcript to export')
 lines=['# @@COURSE_TITLE@@ · @@DAY@@', '', '本机语音转录 · 时间为录播内位置', '']
 missing=checkpoint['recognition_coverage']['missing_seconds']
 if missing:
  lines.extend([f'> 本次转录仍有约 {missing:.1f} 秒识别缺口。', ''])
 for segment in segments:
  start,end=timestamp(segment['start_ms']),timestamp(segment['end_ms'])
  lines.extend([f'## {start}–{end}', '', segment['text'], ''])
 atomic(OUT/'transcript.md','\n'.join(lines).encode())
save();t=threading.Thread(target=monitor,daemon=True);t.start()
inhibitor=subprocess.Popen(['/usr/bin/caffeinate','-i','-w',str(os.getpid())],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
 save(status='running')
 code=invoke(cmd+['run','--hours','8','--allow-active-actions']+(['--retry-failed'] if RETRY else [])+(['--confirm-review-retry'] if RETRY and CONFIRM_REVIEW else []),'run-private.log');checkpoint=export_transcripts()
 progress=STORE.read('progress.enc');lesson=progress.get('lectures',{}).get(TAG,{})
 if lesson.get('status')=='paused':
  save(status='paused',phase=checkpoint.get('stage','acquisition'),error_type=None,saved_blocks=len(checkpoint.get('rows',[])),planned_blocks=len(checkpoint.get('spec',{}).get('plan',{}).get('blocks',[])))
  sys.exit(3)
 if not code and lesson.get('status')=='no_content':
  save(status='no_content',phase='no_content',error_type=None,saved_blocks=len(checkpoint.get('rows',[])),planned_blocks=len(checkpoint.get('spec',{}).get('plan',{}).get('blocks',[])))
  sys.exit(0)
 expected='transcript_ready' if TRANSCRIPT_ONLY else 'complete'
 if code or lesson.get('status')!=expected:
  save(status='failed',phase=checkpoint.get('stage','acquisition'),error_type=checkpoint.get('last_error_type','LocalRunFailed'),saved_blocks=len(checkpoint.get('rows',[])))
  for name in ['summary-draft.md','summary-review.md']:
   p=STORE.root/TAG/name
   if p.exists():shutil.copyfile(p,OUT/name)
  raise RuntimeError('LocalRunFailed')
 if TRANSCRIPT_ONLY:
  export_recognized_transcript(checkpoint)
  save(status='transcript_ready',phase='transcript_ready',error_type=None,saved_blocks=len(checkpoint.get('rows',[])),planned_blocks=len(checkpoint['spec']['plan']['blocks']))
 else:
  save(phase='content_validation')
  if invoke(cmd+['review'],'review-private.log'):raise RuntimeError('LocalReviewExportFailed')
  if (ROOT/'handouts/handout-request.enc').exists():
   save(handout_status='running')
   try:
    result=subprocess.run([str(PY),os.environ['ICOURSE_APP_BRIDGE'],'handout','automatic','--control',str(ROOT)],
                          env=dict(os.environ,ICOURSE_HANDOUT_API=handout_api) if handout_api else os.environ,
                          cwd=BASE,capture_output=True,check=True,timeout=2040)
    response=json.loads(result.stdout)
    ok=response.get('ok')
    if not ok:save(handout_error=response.get('error_type') or response.get('message'))
   except (OSError,KeyError,ValueError,subprocess.SubprocessError):
    ok=False
   save(handout_status='complete' if ok else 'failed')
  save(status='completed' if personal else 'awaiting_content_review',phase='complete' if personal else 'independent_review',error_type=None,saved_blocks=len(checkpoint.get('rows',[])),planned_blocks=len(checkpoint['spec']['plan']['blocks']))
except SystemExit:raise
except BaseException as e:
 if state['status'] not in ('failed','paused'):save(status='paused' if isinstance(e,KeyboardInterrupt) else 'failed',error_type=None if isinstance(e,KeyboardInterrupt) else type(e).__name__)
 try:export_transcripts()
 except Exception:pass
 if state['status']=='failed':atomic(OUT/'failure.md',('# 本地新课处理未完成\n\n课程：@@COURSE_TITLE@@，@@DAY@@（@@COURSE_ID@@/@@SUB_ID@@）。\n\n阶段：'+str(state.get('phase'))+'；错误类型：'+str(state.get('error_type'))+'。\n\n保留音频、转录和加密检查点，可在应用中“重试失败”续跑。未盲目重放模型、推送或邮件。\n').encode())
finally:stop.set();t.join(timeout=6);inhibitor.terminate()
if AGY_MODEL and state['status']=='transcript_ready':
 sys.exit(run_agy_summary())
