import copy
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from scripts.production_db import snapshot
from scripts import production_qwen as pipeline
from src.data.database import Database
from src.pipeline.prepared_lecture import assemble_material
from recognition_fixtures import _load_runner_class, database, fixture
from scripts.production import artifacts as prod_artifacts
from scripts.production import recovery as prod_recovery


class CloudLedgerTests(unittest.TestCase):
    def test_reserved_unknown_call_is_not_repeated_on_resume(self):
        from src.ai.qwen_review_ledger import review_prepared,validate_ledger
        intervals=[dict(start_ms=i*10000,end_ms=i*10000+1000,quote_start_ms=i*10000,
                        quote_end_ms=i*10000+1000,text='疑点',chunk_id=i) for i in range(2)]
        material={'full_chunks':[],'vad_windows':[],'audio_path':'unused','recognition_terms':[]}
        ledger={'intervals':intervals};checkpoints=[]
        save=lambda:checkpoints.append(copy.deepcopy(ledger))
        with patch('src.ai.qwen_review_ledger.config.DOUBAO_ASR_API_KEY','fake'), \
             patch('src.ai.doubao_asr.rescue_intervals_pcm',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt): review_prepared(material,[],MagicMock(),ledger,save)
        self.assertEqual(checkpoints[-1]['attempts'][0]['status'],'reserved')
        self.assertEqual(ledger['seconds'],1)
        def rescue(path,key,windows,**kwargs):
            self.assertEqual(windows,[intervals[1]])
            return [(windows[0],[{'start_ms':10000,'end_ms':11000,'text':'复核版本'}])],1,False
        with patch('src.ai.qwen_review_ledger.config.DOUBAO_ASR_API_KEY','fake'), \
             patch('src.ai.doubao_asr.rescue_intervals_pcm',side_effect=rescue) as transport:
            result=review_prepared(material,[],MagicMock(),ledger,save)
            review_prepared(material,[],MagicMock(),ledger,save)
        self.assertEqual(transport.call_count,1);self.assertEqual(ledger['seconds'],2)
        self.assertEqual(result['uncertain_calls'],1);validate_ledger(ledger)

    def test_tampered_or_excessive_quota_is_rejected(self):
        from src.ai.qwen_review_ledger import validate_ledger
        for ledger in ({'seconds':1},{'attempts':[{'seconds':-1,'interval':{'start_ms':0,'end_ms':1000},'status':'reserved'}], 'seconds':-1}):
            with self.assertRaises(ValueError):validate_ledger(ledger)


class RecoveryBoundaryTests(unittest.TestCase):
    def test_later_lost_finalization_cannot_refund_an_older_artifact(self):
        with patch.object(prod_recovery,'last_finalization_attempt',return_value=2):
            with self.assertRaises(ValueError):pipeline.validate_checkpoint_age({'attempt.json':b'1'},'99',0)
            pipeline.validate_checkpoint_age({'attempt.json':b'2'},'99',0)

    def test_weak_speech_rescue_keeps_whole_lecture_quota(self):
        from src.ai.qwen_review_ledger import review_prepared
        material={'full_chunks':[],'vad_windows':[],'audio_path':'unused','recognition_terms':[],
                  'audio_seconds':60,'transcript':'','weak_windows':[{'start_ms':0,'end_ms':20000,'text':''}]}
        state={'review_scope':'full'};saved=[]
        def recognize(path,key,windows,**kw):
            self.assertEqual(saved[-1]['seconds'],20)
            self.assertEqual(saved[-1]['attempts'][0]['status'],'reserved')
            return [(windows[0],[{'start_ms':0,'end_ms':20000,'text':'恢复实际讲话'}])],20,False
        with patch('src.ai.qwen_review_ledger.config.DOUBAO_ASR_API_KEY','fake'), \
             patch('src.ai.doubao_asr.rescue_intervals_pcm',side_effect=recognize):
            result=review_prepared(material,[],MagicMock(),state,lambda:saved.append(copy.deepcopy(state)))
        self.assertEqual(state['seconds'],20);self.assertEqual(len(result['weak_rescues']),1)
        self.assertEqual(result['variants'],[]);self.assertTrue(state['complete'])

    def test_cloud_caps_apply_across_all_candidates(self):
        from src.ai.qwen_review_ledger import review_prepared
        intervals=[dict(start_ms=i*60000,end_ms=(i+1)*60000,quote_start_ms=i*60000,
                        quote_end_ms=(i+1)*60000,text='疑点') for i in range(18)]
        state={'intervals':intervals};material={'full_chunks':[],'vad_windows':[],
                'audio_path':'unused','recognition_terms':[]}
        with patch('src.ai.qwen_review_ledger.config.DOUBAO_ASR_API_KEY','fake'), \
             patch('src.ai.doubao_asr.rescue_intervals_pcm',return_value=([],60,False)) as recognize:
            review_prepared(material,[],MagicMock(),state,lambda:None)
        self.assertEqual(recognize.call_count,15);self.assertEqual(state['seconds'],900)
        self.assertLessEqual(len(state['attempts']),40)

    def test_saved_review_variants_survive_missing_api_key(self):
        Runner=_load_runner_class();plan,results=fixture();material=assemble_material(plan,results)
        with tempfile.TemporaryDirectory() as tmp:
            db=database(Path(tmp)/'course.db');llm=MagicMock();llm.summarize.return_value=('摘要','test')
            runner=Runner(None,db,MagicMock(),MagicMock(),llm,MagicMock())
            review={'seconds':0,'complete':True,'material':{'variants':[{'original_quote':'疑点','cloud_text':'已有复核证据'}]}}
            with patch('src.runtime.config.DOUBAO_ASR_API_KEY',''):
                runner.run('10','概率论',{'sub_id':'1'},prepared_asr=material,review_state=review,checkpoint=lambda:None)
            self.assertIn('已有复核证据',llm.summarize.call_args.args[1]);db.conn.close()


class CompletedSummaryRecoveryTests(unittest.TestCase):
    def test_saved_summary_before_processed_marker_recovers_without_llm(self):
        Runner=_load_runner_class()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{
            'RUNNER_TEMP':tmp,'GITHUB_RUN_ID':'99','COURSE_SLOT':'0','DB_ENCRYPTION_KEY':'k'*32,
            'QWEN_PRODUCTION_TASK':'true','GITHUB_ACTIONS':'false','AUTO_COURSE_TERMS':'false'}):
            root=pipeline.root();(root/'inbox').mkdir()
            db=database(root/'fixture.db');db.update_summary('1','已保存的摘要','test')
            self.assertIsNone(db.get_lecture('1')['processed_at'])
            payload=snapshot(db,root/'snapshot.db');db.conn.close()
            spec={'course_id':'10','course_title':'概率论','lecture':{'sub_id':'1'},'mode':'finished'}
            pipeline.encode({'specification.json':pipeline.shards.encoded(spec),'database.db':payload},
                            'prepared',root/'inbox'/'prepared.enc')
            with patch.dict('sys.modules', {'src.pipeline.lecture_runner':SimpleNamespace(LectureRunner=Runner)}), \
                 patch.object(prod_artifacts,'artifact',return_value=False),patch('src.ai.summarizer.Summarizer') as llm:
                pipeline.gather()
            llm.assert_not_called();saved=pipeline.decode(root/'out'/'state.enc','state')
            path=root/'verified.db';path.write_bytes(saved['database.db']);db=Database(str(path))
            self.assertIsNotNone(db.get_lecture('1')['processed_at']);self.assertEqual(db.get_lecture('1')['summary'],'已保存的摘要')
            self.assertIsNone(db.get_lecture('1')['emailed_at']);db.conn.close()

if __name__=='__main__':unittest.main()
