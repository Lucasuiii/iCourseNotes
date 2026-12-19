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

    def test_callback_is_always_sent_over_canonical_https(self):
        path = '/api-uc/login/oauth2/code/biam-uc?state=test'
        for origin in ('https://ID.FUDAN.EDU.CN:443', 'http://id.fudan.edu.cn'):
            request = Mock(return_value=Mock(is_redirect=False))
            self.flow.session.request = request
            self.flow.request(origin + path, data={'ticket': 'test'})
            self.assertEqual(request.call_args.args, ('POST', 'https://id.fudan.edu.cn' + path))

    def test_unsafe_redirect_never_receives_form(self):
        for host in ('id.fudan.edu.cn:8443', 'id.fudan.edu.cn.example.org', 'x@id.fudan.edu.cn'):
            redirect = Mock(is_redirect=True, status_code=307, url='https://id.fudan.edu.cn/',
                            headers={'Location': 'https://' + host + '/'})
            request = Mock(return_value=redirect)
            self.flow.session.request = request
            with self.assertRaisesRegex(EnrollmentError, '账号中心跳转'):
                self.flow.request('/', data={'ticket': 'test'})
            request.assert_called_once()

    def test_no_browser_navigation_after_oauth_callback(self):
        callback = 'https://id.fudan.edu.cn/api-uc/login/oauth2/code/biam-uc'
        redirect = Mock(is_redirect=True, status_code=302, url=callback,
                        headers={'Location': 'https://example.org/home'})
        self.flow.session.request = Mock(return_value=redirect)
        self.assertIs(self.flow.request(callback), redirect)
        self.flow.session.request.assert_called_once()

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
