import base64
import unittest
from unittest.mock import Mock

from Crypto.Util.Padding import pad
from scripts.mac_otp_enrollment import Enrollment, EnrollmentError, envelope


class EnrollmentTests(unittest.TestCase):
    def setUp(self):
        self.flow = Enrollment()
        self.flow.session.request = Mock(side_effect=AssertionError("unexpected network request"))
        self.flow.api = Mock()

    def test_redirect_rejected_before_request(self):
        with self.assertRaises(EnrollmentError):
            self.flow.request('//example.org/')
        self.flow.session.request.assert_not_called()

    def test_login_challenge(self):
        start = Mock(url='https://id.fudan.edu.cn/#/login?lck=a&entityId=b')
        methods, challenge = Mock(), Mock()
        methods.json.return_value = {'data': [{'moduleCode': 'userAndPwd', 'authChainCode': 'pwd'}]}
        challenge.json.return_value = {'result': True, 'pic': 'data:image/png;base64,YQ=='}
        self.flow.request = Mock(side_effect=[start, methods, challenge])
        self.assertEqual(self.flow.step('login', {'student': '123', 'password': 'test'}),
                         {'stage': 'captcha', 'image': 'YQ=='})
        self.flow.api.assert_not_called()

    def test_manual_puzzle_and_countdown(self):
        self.flow.stage = 'mobile'
        self.flow.mobile = '1234'
        self.flow.api.side_effect = [{'result': True}, {'token': 'p', 'originalImageBase64': 'bg',
                                     'jigsawImageBase64': 'piece'}, {'result': True},
                                     {'result': True, 'intervalTime': 35}]
        self.assertEqual(self.flow.step('send')['stage'], 'puzzle')
        self.assertEqual(self.flow.step('solve', '22'), {'stage': 'sms', 'wait': 35})
        with self.assertRaises(EnrollmentError):
            self.flow.step('send')
        self.assertEqual(self.flow.api.call_count, 4)

    def test_only_release_key_after_confirmation(self):
        seed = 'JBSWY3DPEHPK3PXP'
        payload = base64.b64encode(envelope().encrypt(pad(seed.encode(), 16))).decode()
        for confirmed in (False, True):
            self.flow.stage = 'sms'
            self.flow.api.side_effect = [{'token': 'test'}, {'otpKey': payload}, {'result': confirmed}]
            if confirmed:
                self.assertEqual(self.flow.step('bind', '123456'), {'stage': 'confirmed', 'secret': seed})
            else:
                with self.assertRaises(EnrollmentError):
                    self.flow.step('bind', '123456')
                self.assertEqual(self.flow.stage, 'restart')
