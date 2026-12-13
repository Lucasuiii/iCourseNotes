"""Shared 16 kHz PCM preparation and checkpointed block lifecycle."""
import gc
import re
import time

from src.ai.qwen_model import RATE
from src.runtime import config


class BlockTranscriber:
    def __init__(self, num_threads=None):
        self._model=None
        self._num_threads=num_threads or config.ASR_NUM_THREADS
        self._last_duration=0.0
        self._media_duration=None
        self._last_speech_windows=[]
        self.last_vad_windows=[]
        self.last_chunks=[]
        self.last_prepare_stats={}
        self._terms=[]

    @property
    def last_audio_duration(self): return self._last_duration

    @property
    def last_media_duration(self): return self._media_duration

    @property
    def last_speech_windows(self): return self._last_speech_windows

    def reset_lecture_state(self):
        self._last_speech_windows=[];self.last_chunks=[];self.last_vad_windows=[]
        self._last_duration=0.0;self._media_duration=None

    def set_terms(self, terms):
        """Override for backends that support contextual prompting."""

    def _init(self):
        raise NotImplementedError

    def _recognize_resilient(self, samples, block, deadline):
        raise NotImplementedError

    def release_model(self):
        self._model = None
        gc.collect()

    def _plan(self, windows, duration, audio_path):
        raise NotImplementedError

    def _drain_vad(self, vad, windows):
        while not vad.empty():
            segment=vad.front
            windows.append((segment.start/RATE,(segment.start+len(segment.samples))/RATE))
            vad.pop()

    def prepare_pcm_stream(self, read_fn, is_eof_fn, stderr_provider, return_code_fn,
                            timeout=18000, wait_on_empty_sec=0.1, label='tail', audio_path=None,
                            idle_timeout=None):
        import numpy as np
        import sherpa_onnx
        from src.ai.transcriber import NoAudioStreamError
        if not audio_path:
            raise ValueError('ASR requires the local PCM file for bounded disk reads')
        self._last_speech_windows=[];self.last_chunks=[];self.last_vad_windows=[]
        self._last_duration=0;self._media_duration=None
        cfg=sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model=config.SILERO_VAD_PATH
        cfg.silero_vad.threshold=0.5
        cfg.silero_vad.min_silence_duration=0.8
        cfg.silero_vad.min_speech_duration=0.25
        cfg.silero_vad.max_speech_duration=28.0
        cfg.sample_rate=RATE;cfg.num_threads=1
        vad=sherpa_onnx.VoiceActivityDetector(cfg,buffer_size_in_seconds=60)
        began=time.monotonic();progress=began;total=0;pending=b'';eof=False
        self.last_prepare_stats={}
        try:
            while True:
                now=time.monotonic()
                if now-began>timeout: raise TimeoutError('Audio preparation deadline exceeded')
                raw=read_fn(512*4)
                if not raw and is_eof_fn():
                    # Drain final samples written between an empty read and exit.
                    raw=read_fn(512*4)
                    if not raw:
                        eof=True
                        break
                if raw:
                    progress=time.monotonic()
                    pending+=raw
                    if len(pending)<512*4: continue
                    block,pending=pending[:512*4],pending[512*4:]
                    vad.accept_waveform(np.frombuffer(block,dtype=np.float32))
                    total+=512;self._drain_vad(vad,self.last_vad_windows)
                else:
                    if idle_timeout is not None and now-progress>idle_timeout:
                        raise TimeoutError('Audio preparation stalled')
                    time.sleep(wait_on_empty_sec)
        finally:
            ended=time.monotonic()
            self.last_prepare_stats={'elapsed_seconds':ended-began,
                'idle_seconds':ended-progress,'timeout_seconds':timeout,
                'idle_timeout_seconds':idle_timeout,'stream_eof':eof}
        if pending:
            if len(pending)%4: raise RuntimeError('Incomplete PCM sample')
            samples=np.frombuffer(pending,dtype=np.float32)
            total+=len(samples)
            vad.accept_waveform(np.pad(samples,(0,512-len(samples))))
        vad.flush();self._drain_vad(vad,self.last_vad_windows)
        del vad
        stderr=stderr_provider().decode(errors='replace')
        if 'does not contain any stream' in stderr or 'matches no streams' in stderr:
            raise NoAudioStreamError('No audio stream')
        if return_code_fn() not in (None,0): raise RuntimeError('Audio download failed')
        if total==0: raise RuntimeError('No decoded audio')
        self._last_duration=total/RATE
        match=re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)',stderr)
        if match: self._media_duration=int(match[1])*3600+int(match[2])*60+float(match[3])
        self.last_vad_windows=[(a,min(b,self._last_duration)) for a,b in self.last_vad_windows if a<self._last_duration]
        return self._plan(self.last_vad_windows, self._last_duration, audio_path)

    def recognize_blocks(self, blocks, load_samples, *, checkpoint=None, timeout=18000, keep_model=False):
        """Decode immutable original blocks; leave global ordering/dedupe to caller."""
        self.last_chunks=[]
        self._last_speech_windows=[]
        began=time.monotonic()
        try:
            if timeout <= 0:
                raise TimeoutError('ASR block timeout')
            self._init()
            for i, block in enumerate(blocks):
                if time.monotonic()-began>=timeout:
                    raise TimeoutError('ASR block timeout')
                samples=load_samples(block)
                expected=round(block['end']*RATE)-round(block['start']*RATE)
                if len(samples)!=expected:
                    raise RuntimeError('Incomplete ASR audio block')
                started=time.monotonic()
                row=self._recognize_resilient(samples,block,began+timeout)
                row.update(start=block['start'],end=block['end'],
                           chunk_id=block['chunk_id'],decode_seconds=time.monotonic()-started)
                self.last_chunks.append(row)
                for a,b in self.last_vad_windows:
                    a,b=max(a,row['start']),min(b,row['end'])
                    if b>a:
                        self._last_speech_windows.append({'start_ms':round(a*1000),'end_ms':round(b*1000),
                            'text':row['text'],'chunk_id':row['chunk_id']})
                if checkpoint:
                    checkpoint(self.last_chunks)
                print(f'[ASR] Block {i+1}/{len(blocks)} completed.',flush=True)
                del samples;gc.collect()
        finally:
            if not keep_model:
                self.release_model()
        return self.last_chunks
