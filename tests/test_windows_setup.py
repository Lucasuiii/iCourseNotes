"""First-run configuration, migration and Windows UIS wiring."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from windows_app.settings import ClientError, Settings, diagnostic
from windows_app import worker


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='设置 fixture ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = Settings(self.root/'workspace')
        self.enterContext(patch.dict(os.environ, {'ICOURSE_SUMMARY_PROMPTS_FILE': str(self.root/'summary-prompts.json')}))

    def test_custom_ai_routes_and_key_isolation(self):
        from windows_app.ai_services import public_profiles, available_models
        from src.ai import desktop_api
        self.addCleanup(desktop_api.configure, None)
        services = [dict(id=kind, name=kind, kind=kind, key='fixture-secret', base='https://example.org/v1',
                         model='default', maxTokens=4096) for kind in ('openai', 'anthropic')]
        config = dict(primary='openai', services=services, tasks={'vision': dict(service='anthropic', model='vision-id')})
        self.settings.save({'ai_profiles': config})
        saved = self.settings.load()
        visible = public_profiles(saved['ai'])
        self.assertNotIn('fixture-secret', json.dumps(visible))
        with patch.dict(os.environ, AGY_ENABLED='false'):
            worker.configure_ai(saved)
            self.assertEqual(desktop_api.route('vision')[1], 'vision-id')
            self.assertEqual(desktop_api.route('summary')[1], 'default')
            self.assertEqual(desktop_api.route('vision')[0].protocol, 'anthropic')
            snapshot = worker._summary_provider_snapshot(saved, None)
            self.assertNotIn('fixture-secret', json.dumps(snapshot))
        with patch.dict(os.environ, AGY_ENABLED='true'):
            worker.configure_ai(saved)
            self.assertIsNone(desktop_api.route('summary'))
        self.settings.save({'ai_profiles': visible})
        self.assertEqual(self.settings.load()['ai'], config)
        visible['services'][0]['base'] = 'https://other.example/v1'
        with patch('src.ai.desktop_api.models') as fetch:
            with self.assertRaises(ClientError):
                available_models(visible['services'][0], config)
            fetch.assert_not_called()
        with self.assertRaises(ClientError):
            self.settings.save({'ai_profiles': visible})

    def test_separate_cloud_and_local(self):
        self.settings.save({'GITHUB_REPOSITORY': 'demo/fork', 'local_course_mode': 'custom', 'COURSE_IDS': '123'})
        with patch('windows_app.settings.subprocess.run') as run:
            self.settings.update_cloud('demo/fork', '345,123')
            self.assertEqual(run.call_args.kwargs['input'], b'345,123')
            self.assertEqual(run.call_args.args[0][-1], 'demo/fork')
            with self.assertRaises(ClientError):
                self.settings.update_cloud('demo/other', '123')
            run.assert_called_once()
        self.assertEqual(self.settings.load()['values']['COURSE_IDS'], '123')
        self.settings.save({'local_course_mode': 'custom', 'COURSE_IDS': ''})
        self.assertNotIn('COURSE_IDS', self.settings.load()['values'])
        self.assertEqual(self.settings.load()['cloud_courses']['demo/fork'], '345,123')

    def test_pause_and_resume_cloud_without_changing_local_selection(self):
        self.settings.save({'GITHUB_REPOSITORY': 'demo/fork', 'local_course_mode': 'custom', 'COURSE_IDS': ''})
        with patch('windows_app.settings.subprocess.run') as run:
            for ids in ('123', '', '456'):
                self.settings.update_cloud('demo/fork', ids)
                self.assertEqual(run.call_args.kwargs['input'], ids.encode())
                current = self.settings.load()
                self.assertEqual(current['cloud_courses']['demo/fork'], ids)
                self.assertEqual(current['local_course_mode'], 'custom')
                self.assertNotIn('COURSE_IDS', current['values'])
            with self.assertRaises(ClientError):
                self.settings.update_cloud('demo/fork', 'oops')
            self.assertEqual(run.call_count, 3)

    def _save_and_diagnose(self, changes):
        self.settings.save(changes)
        return diagnostic(self.settings.load()['values'], check_gpu=False)

    def test_import_old_project_keeps_working_settings_and_normalizes_uis(self):
        project = self.root/'课程源码'
        private = project/'.local-history-refresh'
        private.mkdir(parents=True)
        (private/'settings.json').write_text(json.dumps({'env_files':['.env.local'],
                                                        'key_file':'.local-history-refresh/db.key'}), encoding='utf-8')
        (private/'db.key').write_text('a'*40, encoding='utf-8')
        (project/'.env.local').write_text('StuId=123456\nUISPsw="password $(literal)"\n'
            'UIS_OTP_SECRET=jbsw y3dp-ehpk3pxp\nCOURSE_IDS=12, 13\nDEEPSEEK_API_KEY=old\n', encoding='utf-8')
        self.settings.save({'DEEPSEEK_API_KEY': 'saved'})
        previous_key = self.settings.load()['local_key']
        self.settings.import_project(project)
        saved = self.settings.load()['values']
        self.assertEqual(saved['DB_ENCRYPTION_KEY'], 'a'*40)
        self.assertEqual(saved['STUID'], '123456')
        self.assertEqual(saved['UISPSW'], 'password $(literal)')
        self.assertEqual(saved['UIS_OTP_SECRET'], 'JBSWY3DPEHPK3PXP')
        self.assertEqual(saved['COURSE_IDS'], '12,13')
        self.assertEqual(saved['DEEPSEEK_API_KEY'], 'saved')
        self.assertEqual(self.settings.load()['local_key'], previous_key)
        with patch.dict(os.environ, {}, clear=True):
            worker.configure(self.settings.load())
            self.assertEqual(os.environ['StuId'], '123456')
            self.assertEqual(os.environ['UIS_OTP_SECRET'], 'JBSWY3DPEHPK3PXP')
        checks = diagnostic(saved, check_gpu=False)
        self.assertNotIn('campus_credentials', checks['recognition_missing'])
        self.assertNotIn('summary_provider', checks['recognition_missing'])
        self.assertNotIn('JBSWY3DPEHPK3PXP', repr(checks))

    def test_import_refuses_external_configuration_or_wrong_notebook(self):
        project = self.root/'project'
        private = project/'.local-history-refresh'
        private.mkdir(parents=True)
        (self.root/'outside').write_text('STUID=222222\n', encoding='utf-8')
        (private/'settings.json').write_text(json.dumps({'env_files':['../outside']}), encoding='utf-8')
        with self.assertRaises(ClientError):
            self.settings.import_project(project)
        self.settings.save({'DB_ENCRYPTION_KEY': 'saved'*8})
        (private/'settings.json').unlink()
        (project/'.env.local').write_text('DB_ENCRYPTION_KEY='+'x'*40+'\nSTUID=333333\n', encoding='utf-8')
        with self.assertRaises(ClientError):
            self.settings.import_project(project)
        self.assertNotIn('STUID', self.settings.load()['values'])

    def test_pasting_single_use_code_is_rejected_without_changing_saved_config(self):
        self.settings.save({'UIS_OTP_SECRET': 'JBSWY3DPEHPK3PXP'})
        with self.assertRaises(ClientError):
            self.settings.save({'UIS_OTP_SECRET': '123456'})
        self.assertEqual(self.settings.load()['values']['UIS_OTP_SECRET'], 'JBSWY3DPEHPK3PXP')

    def test_worker_applies_uis_settings_before_importing_auth(self):
        self.settings.save({'STUID': '654321', 'UISPSW': 'fixture secret',
                            'UIS_OTP_SECRET': 'JBSWY3DPEHPK3PXP'})
        script = '''
from windows_app import worker

def scan(root, settings, course_ids=None):
    from src.runtime import config
    from src.api.webvpn import AuthenticationError
    assert config.STUDENT_ID == '654321'
    assert config.PASSWORD == 'fixture secret'
    assert config.UIS_OTP_SECRET == 'JBSWY3DPEHPK3PXP'
    raise AuthenticationError('second_factor_rejected')

worker.scan = scan
worker.main()
'''
        request = {'root': str(self.root), 'settings': self.settings.load(), 'command': 'scan'}
        env = {key: value for key, value in os.environ.items() if key not in ('StuId', 'UISPsw', 'UIS_OTP_SECRET')}
        process = subprocess.run([sys.executable, '-c', script], input=json.dumps(request).encode(),
                                 env=env, capture_output=True, check=True, timeout=30)
        packet = json.loads(process.stdout)
        self.assertFalse(packet['ok'])
        self.assertIn('核对绑定密钥', packet['message'])
        self.assertNotIn('fixture secret', packet['message'])

    @unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
    def test_wizard_uses_a_masked_totp_field_and_preserves_failed_input(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QLineEdit
        from windows_app.setup_ui import SetupDialog

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        controller = unittest.mock.Mock(workspace=self.settings.root)
        controller.save_settings.side_effect = self._save_and_diagnose

        def call(action, callback, **_):
            callback(action())

        dialog = SetupDialog(controller, call, {}, first_launch=True)
        self.assertEqual(dialog.pages.currentIndex(), 0)
        dialog._show_page(1)
        otp = dialog.edits['UIS_OTP_SECRET']
        self.assertEqual(otp.echoMode(), QLineEdit.EchoMode.Password)
        otp.setText('123456')
        dialog._save()
        self.assertIn('Base32', dialog.feedback.text())
        self.assertEqual(otp.text(), '123456')
        self.assertFalse(dialog.busy)

    def test_agy_settings_validation_and_summary_provider_diagnostic(self):
        with self.assertRaises(ClientError):
            self.settings.save({'AGY_MODEL': 'evil; rm -rf'})
        self.settings.save({'AGY_ENABLED': True, 'AGY_MODEL': 'gemini-4-hydrogen-high'})
        saved = self.settings.load()['values']
        self.assertEqual(saved['AGY_ENABLED'], 'true')
        self.assertEqual(saved['AGY_MODEL'], 'gemini-4-hydrogen-high')

        with patch('src.ai.agy_provider.find_agy_executable', return_value='/usr/local/bin/agy'):
            ok = diagnostic(saved, check_gpu=False)
        self.assertTrue(ok['agy_enabled'])
        self.assertTrue(ok['agy_available'])
        self.assertEqual(ok['agy_model'], 'gemini-4-hydrogen-high')
        self.assertNotIn('summary_provider', ok['recognition_missing'])

        with patch('src.ai.agy_provider.find_agy_executable', return_value=None):
            missing = diagnostic(saved, check_gpu=False)
        self.assertFalse(missing['agy_available'])
        self.assertIn('summary_provider', missing['recognition_missing'])

    @unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
    def test_setup_dialog_exposes_agy_toggle_and_model_selection(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from windows_app.setup_ui import SetupDialog

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        controller = unittest.mock.Mock(workspace=self.settings.root)
        controller.save_settings.side_effect = self._save_and_diagnose

        def call(action, callback, **_):
            callback(action())

        status = {'agy_enabled': False, 'agy_available': True, 'agy_model': 'gemini-4-neon-medium'}
        dialog = SetupDialog(controller, call, status, first_launch=False)
        self.assertFalse(dialog.agy.isChecked())
        self.assertFalse(dialog.agy_model.isEnabled())
        dialog.agy.setChecked(True)
        self.assertTrue(dialog.agy_model.isEnabled())
        idx = dialog.agy_model.findData('gemini-4-hydrogen-high')
        self.assertGreaterEqual(idx, 0)
        dialog.agy_model.setCurrentIndex(idx)
        dialog._save()
        saved = self.settings.load()['values']
        self.assertEqual(saved['AGY_ENABLED'], 'true')
        self.assertEqual(saved['AGY_MODEL'], 'gemini-4-hydrogen-high')

    @unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
    def test_invalid_otp_does_not_commit_prompt_draft(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from windows_app.controller import Controller
        from windows_app.setup_ui import SetupDialog
        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        ctrl = Controller(self.settings.root)
        self.addCleanup(ctrl.close)
        dialog = SetupDialog(ctrl, lambda action, done, **kw: done(action()), {}, first_launch=False)
        self.addCleanup(dialog.close)
        with patch('windows_app.prompts_ui.QInputDialog.getText', return_value=('提纲', True)):
            dialog.prompts_panel._name_style('new')
        dialog.prompts_panel.profile_edit.setPlainText('只写提纲')
        dialog.edits['UIS_OTP_SECRET'].setText('123456')
        dialog._save()
        self.assertIn('Base32', dialog.feedback.text())
        self.assertTrue(dialog.prompts_panel.dirty)
        self.assertTrue(ctrl.summary_prompts()['using_default_profile'])
        dialog.edits['UIS_OTP_SECRET'].clear()
        dialog._save()
        self.assertEqual(ctrl.summary_prompts()['personal_profile'], '只写提纲')

    def test_joint_save_validates_both_and_restores_private_settings_on_io_failure(self):
        from src.ai import summary_prompts
        cfg = self.root / 'summary-prompts.json'
        with patch.dict(os.environ, {'ICOURSE_SUMMARY_PROMPTS_FILE': str(cfg)}):
            original = self.settings.path.read_bytes()
            prompts = {'personal_profile': '仅用英文'}
            changes = {'COURSE_IDS': '123'}
            with self.assertRaises(ClientError):
                self.settings.save({'UIS_OTP_SECRET': '123456'}, prompts=prompts)
            self.assertFalse(cfg.exists())
            with self.assertRaises(ClientError):
                self.settings.save(changes, prompts={'personal_profile': 'x' * 2001})
            self.assertEqual(self.settings.path.read_bytes(), original)
            with patch.object(summary_prompts, 'save_config', side_effect=OSError), self.assertRaises(ClientError):
                self.settings.save(changes, prompts=prompts)
            self.assertEqual(self.settings.path.read_bytes(), original)
            self.settings.save(changes, prompts=prompts)
            self.assertEqual(self.settings.load()['values']['COURSE_IDS'], '123')
            self.assertEqual(summary_prompts.load_config()['personal_profile'], '仅用英文')

    def test_controller_summary_prompts_round_trip(self):
        from windows_app.controller import Controller
        cfg = self.root / 'summary-prompts.json'
        with patch.dict(os.environ, {'ICOURSE_SUMMARY_PROMPTS_FILE': str(cfg)}):
            ctrl = Controller(self.root / 'win-ws')
            try:
                snap = ctrl.summary_prompts()
                self.assertTrue(snap['using_default_profile'])
                self.assertEqual(snap['profiles'], [])
                updated = ctrl.save_summary_prompts({
                    'personal_profile': '每节先列三条核心结论。',
                    'course_instructions': {
                        '38102': {
                            'course_title': '高等代数（上）',
                            'term_label': '2026–2027 秋季学期',
                            'instructions': '保留反例与前提条件。',
                        }
                    },
                })
                self.assertFalse(updated['using_default_profile'])
                self.assertEqual(updated['course_instructions']['38102']['term_label'], '2026–2027 秋季学期')
                with self.assertRaises(ClientError):
                    ctrl.save_summary_prompts({'personal_profile': 'x' * 2500})
            finally:
                ctrl.close()

    @unittest.skipUnless(importlib.util.find_spec('PySide6') is not None, 'Qt is a desktop-only dependency')
    def test_setup_dialog_named_styles_and_term_filter(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from windows_app.setup_ui import SetupDialog

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        cfg = self.root / 'summary-prompts.json'
        notes = [
            {'course_id': '38102', 'course_title': '高等代数（上）', 'term_label': '2026–2027 秋季学期'},
            {'course_id': '35210', 'course_title': '概率论', 'term_label': '2025–2026 春季学期'},
        ]
        saved_payloads = []
        controller = unittest.mock.Mock(workspace=self.settings.root)
        controller.save_summary_prompts.side_effect = lambda payload: saved_payloads.append(payload) or payload
        controller.save_settings.side_effect = self._save_and_diagnose

        def call(action, callback, **_):
            callback(action())

        with patch.dict(os.environ, {'ICOURSE_SUMMARY_PROMPTS_FILE': str(cfg)}):
            controller.summary_prompts.side_effect = ClientError('配置损坏')
            cfg.write_text('{', encoding='utf-8')
            dialog = SetupDialog(controller, call, {}, first_launch=False, notes=notes)
            self.assertFalse(dialog.prompts_panel.isEnabled())
            controller.summary_prompts.assert_called_once()
            self.assertEqual(cfg.read_text(encoding='utf-8'), '{')
            cfg.unlink()
            from src.ai.summary_prompts import prompt_snapshot
            controller.summary_prompts.side_effect = prompt_snapshot
            controller.settings.return_value = {}
            dialog._recheck()
            self.assertTrue(dialog.prompts_panel.isEnabled())
            panel = dialog.prompts_panel
            self.assertEqual(panel.term_combo.currentText(), '2026–2027 秋季学期')
            self.assertEqual(panel.course_combo.count(), 1)
            panel.term_combo.setCurrentText('全部学期')
            self.assertEqual(panel.course_combo.count(), 2)
            panel.course_search.setText('35210')
            self.assertEqual(panel.course_combo.count(), 1)
            self.assertEqual(panel.course_combo.currentData(), '35210')

            self.assertTrue(panel.profile_edit.isReadOnly())
            self.assertEqual(panel.style_combo.count(), 1)
            with patch('windows_app.prompts_ui.QInputDialog.getText', return_value=('数学课', True)):
                panel._name_style('new')
            self.assertEqual(panel.profile_edit.toPlainText(), '')
            panel.profile_edit.setPlainText('用大白话拆解难点。')
            with patch('windows_app.prompts_ui.QInputDialog.getText', return_value=('数学副本', True)):
                panel._name_style('copy')
            self.assertEqual(panel.profile_edit.toPlainText(), '用大白话拆解难点。')
            panel.profile_edit.setPlainText('简写')
            with patch('windows_app.prompts_ui.QInputDialog.getText', return_value=('速查', True)):
                panel._name_style('rename')
            self.assertEqual(panel.style_combo.currentText(), '速查')
            panel.style_combo.setCurrentIndex(0)
            self.assertTrue(panel.profile_edit.isReadOnly())
            panel.style_combo.setCurrentIndex(1)
            self.assertEqual(panel.profile_edit.toPlainText(), '用大白话拆解难点。')
            panel.course_edit.setPlainText('重点写清中心极限定理条件。')
            dialog._download()
            self.assertEqual(panel.profile_edit.toPlainText(), '用大白话拆解难点。')
            self.assertEqual(panel.course_edit.toPlainText(), '重点写清中心极限定理条件。')
            self.assertTrue(panel.dirty)
            dialog._save()
            self.assertEqual(len(saved_payloads), 1)
            self.assertEqual(saved_payloads[0]['profiles'][0]['content'], '用大白话拆解难点。')
            self.assertEqual(saved_payloads[0]['profiles'][1]['content'], '简写')
            self.assertEqual(saved_payloads[0]['active_profile'], saved_payloads[0]['profiles'][0]['id'])
            from PySide6.QtWidgets import QMessageBox
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel):
                panel._delete_style()
            self.assertEqual(panel.style_combo.count(), 3)
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
                panel._delete_style()
            self.assertEqual(panel.style_combo.currentData(), 'default')
            self.assertEqual(panel.style_combo.count(), 2)
            self.assertEqual(saved_payloads[0]['course_instructions']['35210']['term_label'], '2025–2026 春季学期')
