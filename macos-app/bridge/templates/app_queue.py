"""Newest-first queue started by the macOS app, with cooperative pause and resume.

Up to two lectures overlap: the next one starts once the running one is past
acquisition (see PAST_ACQUISITION). A pause request file stops new launches;
running lectures save their checkpoints (the app sends SIGINT to those in local
stages) and the queue ends paused once they have stopped.  `--resume`
continues paused lectures, and failed ones only with `--retry-failed`; finished
lectures are never run again.
"""
import os,sys,json,time,subprocess,signal
from pathlib import Path

# POSIX preserves ignored signals across exec. A background launcher may
# ignore SIGINT, but recognition workers need it to checkpoint on pause.
if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
    signal.signal(signal.SIGINT, signal.default_int_handler)

os.umask(0o077);R=Path(__file__).resolve().parent;PY=Path(sys.executable) if os.environ.get('ICOURSE_PERSONAL')=='1' else R.parent/'qwen-local-asr-test-env/bin/python'
RESUME='--resume' in sys.argv;RETRY='--retry-failed' in sys.argv;CONFIRM_REVIEW='--confirm-review-retry' in sys.argv
ONLY=sys.argv[sys.argv.index('--only')+1] if '--only' in sys.argv else None
targets=json.loads((R/'targets.json').read_text())
if not RESUME:
 with (R/'execution-started.json').open('x') as f:json.dump({'pid':os.getpid(),'started':time.time(),'single_attempt':True,'launched_by':'local-app'},f)
def save(data):
 p=R/'queue-status.tmp';p.write_text(json.dumps(data,ensure_ascii=False,indent=2));p.replace(R/'queue-status.json')
old=json.loads((R/'queue-status.json').read_text()) if RESUME and (R/'queue-status.json').exists() else {}
state={'status':'running','pid':os.getpid(),'started':old.get('started',time.time()),'order':[x['sub_id'] for x in targets],'lectures':old.get('lectures',{}),'publication_authorized':False,'email_authorized':False,'preserve_transcripts':True,'launched_by':'local-app'}
if RESUME:state.update(resumed=time.time(),resume_attempt=int(old.get('resume_attempt',0))+1,retry_failed=RETRY)
save(state)
def lecture_state(control):
 p=control/'execution-status.json';return json.loads(p.read_text()) if p.exists() else {}
# Pipelining: the next lecture may start once every running one is past acquisition, so its
# login and audio fetch overlap the previous recognition, and its recognition overlaps the
# previous summary. The GPU lock in the backend still keeps a single model loaded.
POLL=float(os.environ.get('ICOURSE_QUEUE_POLL','5'))
try:
 sys.path.insert(0,str(R/'repo'))
 from src.engine.queue import can_launch, capacity, resume_arguments
 from src.engine.stages import AFTER_ACQUISITION as PAST_ACQUISITION
except ImportError:
 PAST_ACQUISITION={'vad','ppt','gpu_wait','asr','asr_fallback','summary','candidate_validation','complete','transcript_ready'}
 def capacity(targets):return 1 if any(x.get('agy_model') or x.get('agy_summary_model') for x in targets) else 2
 def can_launch(stages,max_workers):return len(stages)<max_workers and all(s in PAST_ACQUISITION for s in stages)
 def resume_arguments(status,phase,retry_failed=False):
  if status=='paused':return ['--resume']
  if status=='failed' and retry_failed:return ['--resume','--retry-failed']
  if status=='transcript_ready' and phase=='agy_summary':return ['--summary-only']
  return None
MAX_WORKERS=capacity(targets)
def stage_of(item,since):
 try:
  v=json.loads((Path(item['control'])/('lecture-'+item['sub_id'])/'stage.json').read_text())
  return v.get('stage') if v.get('time',0)>=since else None
 except (OSError,ValueError):return None
def plan(item):
 if ONLY and item['sub_id']!=ONLY:return None
 current=lecture_state(Path(item['control']))
 if not current:return []
 if item.get('agy_model'):
  if current.get('status')=='transcript_ready':return ['--summary-only']
  if current.get('phase')=='agy_summary':
   if RETRY and current.get('status') in ('failed','running'):return ['--summary-only']
   return None
 args=resume_arguments(current.get('status'),current.get('phase'),retry_failed=RETRY)
 if args and RETRY and CONFIRM_REVIEW and current.get('status')=='failed' and current.get('error_type')=='SummaryReviewBlocked':return args+['--confirm-review-retry']
 return args
running={};pause_hit=False
def reap():
 global pause_hit
 for sid,(child,item,_,log) in list(running.items()):
  code=child.poll()
  if code is None:continue
  log.close();del running[sid]
  result=lecture_state(Path(item['control'])) or {'status':'coordinator_failed','error_type':'MissingExecutionStatus'}
  state['lectures'][sid]={'status':result.get('status'),'phase':result.get('phase'),'error_type':result.get('error_type'),'returncode':code,'output':item['output']}
  if result.get('status')=='paused':pause_hit=True
def can_start():
 return can_launch([stage_of(item,since) for _,item,since,_ in running.values()],MAX_WORKERS)
def publish():
 latest=max(running.items(),key=lambda kv:kv[1][2]) if running else None
 if latest:state.update(current_sub_id=latest[0],current_course=latest[1][1]['course_title'],current_date=latest[1][1]['date'])
 state.update(worker_pid=latest[1][0].pid if latest else None,active_sub_ids=sorted(running,key=lambda s:running[s][2]),
              active_worker_pids=[running[s][0].pid for s in sorted(running,key=lambda s:running[s][2])]);save(state)
try:
 pending=[(item,extra) for item in targets for extra in [plan(item)] if extra is not None]
 while True:
  reap()
  if (R/'app-pause-request.json').exists():pause_hit=True
  while pending and not pause_hit and can_start():
   item,_=pending.pop(0);extra=plan(item)
   if extra is None:continue
   control=Path(item['control']);log=(control/'coordinator-private.log').open('ab')
   child=subprocess.Popen([str(PY),str(control/'app_run_once.py')]+extra,env=dict(os.environ,DYLD_FALLBACK_LIBRARY_PATH='/opt/homebrew/lib'),stdout=log,stderr=subprocess.STDOUT)
   running[item['sub_id']]=(child,item,time.time(),log)
  publish()
  if not running and (not pending or pause_hit):break
  time.sleep(POLL)
 if pause_hit and (pending or any(v.get('status')=='paused' for v in state['lectures'].values())):state['status']='paused'
 else:
  finals=[lecture_state(Path(x['control'])).get('status') for x in targets]
  if any(s in (None,'paused') for s in finals):state['status']='paused'
  elif all(s=='transcript_ready' for s in finals):state['status']='transcript_ready'
  elif all(s in ('awaiting_content_review','completed','delivered','no_content','cancelled') for s in finals):
   state['status']='awaiting_content_review' if 'awaiting_content_review' in finals else 'completed'
  else:state['status']='finished_with_failures'
 state.update(finished=time.time(),worker_pid=None,active_sub_ids=[],active_worker_pids=[]);save(state)
except BaseException as e:state.update(status='paused' if isinstance(e,KeyboardInterrupt) else 'coordinator_failed',error_type=type(e).__name__,finished=time.time());save(state)
finally:
 try:(R/'app-pause-request.json').unlink()
 except FileNotFoundError:pass
print(json.dumps({'status':state['status']},ensure_ascii=False))
