import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import yaml


ROOT = Path(__file__).resolve().parents[1]


class FormalWorkflowTests(unittest.TestCase):
    def test_daily_primary_and_manual_entry_use_same_bounded_pipeline(self):
        caller=yaml.load((ROOT/'.github/workflows/check.yml').read_text(),Loader=yaml.BaseLoader)
        formal=yaml.load((ROOT/'.github/workflows/parallel_pilot.yml').read_text(),Loader=yaml.BaseLoader)
        child=yaml.load((ROOT/'.github/workflows/qwen_production_lecture.yml').read_text(),Loader=yaml.BaseLoader)
        self.assertEqual([v['cron'] for v in caller['on']['schedule']],['0 10 * * *'])
        self.assertIn('workflow_dispatch',caller['on'])
        self.assertEqual(set(caller['jobs']), {'subscriptions', 'check'})
        self.assertEqual(caller['jobs']['check']['needs'], 'subscriptions')
        self.assertEqual(caller['jobs']['check']['if'], "${{ needs.subscriptions.outputs.enabled == 'true' }}")
        gate = caller['jobs']['subscriptions']
        self.assertEqual(gate['permissions'], {})
        self.assertEqual(gate['outputs']['enabled'], '${{ steps.scope.outputs.enabled }}')
        step, = gate['steps']
        self.assertEqual(step['id'], 'scope')
        self.assertEqual(step['env'], {'COURSE_IDS': '${{ secrets.COURSE_IDS }}'})
        for ids, expected in [('', 'false'), ('123,456', 'true')]:
            with tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp)/'output'
                result = subprocess.run(['bash', '-e', '-c', step['run']], check=True, capture_output=True,
                    env=dict(os.environ, COURSE_IDS=ids, GITHUB_OUTPUT=str(output)))
                self.assertEqual(output.read_text().strip(), 'enabled=' + expected)
                self.assertNotIn(b'123,456', result.stdout + result.stderr)
        self.assertEqual(caller['jobs']['check']['with']['publish_results'],'true')
        self.assertEqual(caller['jobs']['check']['with']['send_email'],'true')
        self.assertEqual(caller['jobs']['check']['uses'],'./.github/workflows/parallel_pilot.yml')
        self.assertIn('concurrency',caller);self.assertIn('concurrency',formal);self.assertNotIn('concurrency',child)
        self.assertEqual(caller['jobs']['check']['with']['caller_holds_lock'],'true')
        self.assertIn('icourse-subrun-',formal['concurrency']['group'])
        self.assertEqual(int(formal['jobs']['lecture']['strategy']['max-parallel'])*int(child['jobs']['asr']['strategy']['max-parallel']),15)
        self.assertEqual(child['jobs']['gather']['needs'],['prepare','asr'])
        self.assertEqual(child['jobs']['publish']['needs'],'gather')
        self.assertEqual(formal['on']['workflow_dispatch']['inputs']['send_email']['default'],'false')
        self.assertEqual(formal['on']['workflow_dispatch']['inputs']['publish_results']['default'],'false')
        self.assertNotIn('asr',str(child['jobs']['publish']['steps']))
        self.assertNotIn('toJSON(secrets)',str(formal))
        self.assertNotIn('SECRETS_CONTEXT',str(child))
        self.assertNotIn('SMTP_PASSWORD',child['jobs']['gather']['env'])
        self.assertEqual(child['jobs']['gather']['env']['DEEPSEEK_API_KEY'],'${{ secrets.DEEPSEEK_API_KEY }}')

if __name__=='__main__':unittest.main()
