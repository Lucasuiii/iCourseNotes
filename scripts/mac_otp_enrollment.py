"""Interactive Fudan account-center enrollment. One private pipe per modal sheet."""
import base64
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.api.webvpn_auth import encrypt_password, totp
from src.runtime.local_setup import validate_input

ORIGIN = 'https://id.fudan.edu.cn'
CALLBACK = '/api-uc/login/oauth2/code/biam-uc'


class EnrollmentError(Exception):
    pass


class ResultForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}
        self.form = None
        self.collecting = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.collecting = attrs.get('id') == 'logon'
            if self.collecting:
                self.form = attrs
        elif self.collecting and tag == 'input' and attrs.get('name'):
            self.fields[attrs['name']] = attrs.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form':
            self.collecting = False


def checked(url, phase='登录'):
    target = urlsplit(url)
    host = target.netloc.lower()
    # Normalize the account center's explicit default port before comparing origins.
    if target.scheme == 'https' and host in ('id.fudan.edu.cn', 'id.fudan.edu.cn:443'):
        return target._replace(netloc='id.fudan.edu.cn').geturl()
    # A reverse proxy may generate an HTTP callback. Never send the ticket over HTTP.
    if (target.scheme == 'http' and host in ('id.fudan.edu.cn', 'id.fudan.edu.cn:80')
            and target.path == CALLBACK):
        return target._replace(scheme='https', netloc='id.fudan.edu.cn').geturl()
    raise EnrollmentError(f'{phase}地址不属于复旦账号中心，已停止。')


def envelope():
    # Account center's prescribed client wire format, never used for local storage.
    return AES.new(b'EUhqeQx0aIOlqBudKGkI0mwfvG8i8iNS', AES.MODE_CBC, b'IqEaoB19Qz7HjD4H')


class Enrollment:
    def __init__(self):
        self.session = requests.Session()
        self.session.trust_env = False
        self.stage = 'start'
        self.retry = 0

    def request(self, path, *, phase="登录", **kwargs):
        url = urljoin(ORIGIN, path)
        for _ in range(10):
            response = self.session.request('POST' if 'data' in kwargs or 'json' in kwargs else 'GET',
                                            checked(url, phase), timeout=(8, 20), allow_redirects=False, **kwargs)
            if not response.is_redirect:
                response.raise_for_status()
                return response
            # The OAuth callback sets the session cookie. Check it via the authenticated
            # account API instead of following the browser's post-login landing page.
            if urlsplit(response.url).path == CALLBACK and response.status_code in (302, 303):
                return response
            url = urljoin(response.url, response.headers['Location'])
            phase = '账号中心跳转'
            if response.status_code not in (307, 308):
                kwargs = {}
        raise EnrollmentError('登录跳转次数过多，请重新打开。')

    def api(self, path, body=None):
        return self.request('/api-uc/' + path, **({} if body is None else {'json': body})).json()

    def advance(self, stage, **kwargs):
        self.stage = stage
        return dict(stage=stage, **kwargs)

    def step(self, action, value=''):
        if self.stage == 'start' and action == 'login':
            self.user, self.password = value['student'], value['password']
            response = self.request('/api-uc/oauth2/authorization/bam')
            fragment = urlsplit(response.url).fragment
            params = parse_qs(fragment.partition('?')[2])
            self.context = {k: params[k][0] for k in ('lck', 'entityId')}
            methods = self.request('/idp/authn/queryAuthMethods', json=self.context).json()['data']
            self.chain = next(m['authChainCode'] for m in methods if m['moduleCode'] == 'userAndPwd')
            check = self.request('/idp/authn/verifyCodeIsNeed', json=dict(
                lang=None, loginName=self.user, chainCode=self.chain, authModuleCode='userAndPwd')).json()
            if check['result']:
                return self.advance('captcha', image=check['pic'].split(',')[-1])
            return self.login('')
        if self.stage == 'captcha' and action == 'captcha':
            return self.login(value)
        if self.stage in ('mobile', 'sms') and action == 'send':
            if time.monotonic() < self.retry:
                raise EnrollmentError('请稍后再获取验证码。')
            if self.api('accountSecurity/getCaptchaConf', {'authType': 'mobile'})['result']:
                return self.puzzle()
            return self.send(None)
        if self.stage == 'puzzle' and action == 'refresh':
            return self.puzzle()
        if self.stage == 'puzzle' and action == 'solve':
            point = json.dumps(dict(x=int(value), y=5), separators=(',', ':'))
            result = self.api('anonymous/checkCaptcha', dict(pointJson=point, token=self.token))
            if result.get('result') is not True:
                return self.puzzle('位置不正确，已更换拼图。')
            return self.send(self.token + '---' + point)
        if self.stage == 'sms' and action == 'bind':
            return self.bind(value)
        raise EnrollmentError('当前验证步骤已失效，请重新开始。')

    def login(self, captcha):
        key = self.request('/idp/authn/getJsPublicKey', data=b'').json()['data']
        key = ''.join(line.strip() for line in key.splitlines() if not line.startswith('---'))
        params = dict(self.context, authModuleCode='userAndPwd', authChainCode=self.chain,
                      requestType='chain_type', authPara=dict(loginName=self.user,
                      password=encrypt_password(self.password, key), verifyCode=captcha))
        self.password = None
        result = self.request('/idp/authn/authExecute', json=params).json()
        if not result.get('loginToken'):
            raise EnrollmentError('登录未通过，请检查学号、密码和图片验证码后重新开始。')
        page = self.request('/idp/authCenter/authnEngine', data={'loginToken': result['loginToken']})
        form = ResultForm()
        form.feed(page.text)
        if not form.form or not form.fields:
            raise EnrollmentError('账号中心要求额外验证，请先在学校网站完成验证。')
        method = 'data' if form.form.get('method', '').lower() == 'post' else 'params'
        landing = self.request(form.form['action'], phase='登录回调', **{method: form.fields})
        if urlsplit(landing.url).path.startswith(('/idp/', '/ac/')):
            raise EnrollmentError('学校要求进一步验证，请先在账号中心完成登录。')
        config = self.api('accountSecurity/getConfigurationByUser', {'code': 'ucChangeOTP'})
        if not isinstance(config.get('value'), list):
            raise EnrollmentError('未取得账号中心的登录状态，请重新登录。')
        if 'mobile' not in config['value']:
            raise EnrollmentError('此账号未开通短信绑定，请使用已有验证器密钥。')
        phone = self.api('user/get')['valueMap'].get('mobile')
        if not phone:
            raise EnrollmentError('请先在学校账号中心绑定手机。')
        self.mobile = phone.removeprefix('{MSK}')
        return self.advance('mobile', phone=self.mobile[-4:])

    def puzzle(self, message=''):
        data = self.api('anonymous/getCaptcha')
        self.token = data['token']
        return self.advance('puzzle', image=data['originalImageBase64'], piece=data['jigsawImageBase64'], message=message)

    def send(self, verification):
        result = self.api('accountSecurity/sendSecurityCode', dict(
            authType='mobile', source='resetOTP', receiver=self.mobile, captchaVerifycation=verification))
        if result.get('result') is not True:
            raise EnrollmentError('短信发送失败，请稍后重试。')
        wait = max(1, int(result.get('intervalTime') or 60))
        self.retry = time.monotonic() + wait
        return self.advance('sms', wait=wait)

    def bind(self, code):
        if not re.fullmatch('[0-9]{4,8}', code):
            raise EnrollmentError('请输入短信中的数字验证码。')
        encrypted = base64.b64encode(envelope().encrypt(pad(code.encode(), 16))).decode()
        result = self.api('accountSecurity/verifySecurityCode',
                          dict(authType='mobile', securityCode='{ENC}' + encrypted))
        if result.get('result') is False or not result.get('token'):
            raise EnrollmentError('短信验证码错误或已过期。')
        token = result['token']
        info = self.api('accountSecurity/getOTPInfo', dict(token=token))
        decoded = unpad(envelope().decrypt(base64.b64decode(info['otpKey'])), 16).decode()
        secret = validate_input({'UIS_OTP_SECRET': decoded})['UIS_OTP_SECRET']
        self.stage = 'restart'
        reply = self.api('accountSecurity/bindOtp', dict(token=token, otpCode=totp(secret)))
        if reply.get('result') is not True:
            raise EnrollmentError('学校未确认绑定，请检查系统时间后重新开始。')
        return self.advance('confirmed', secret=secret)


if __name__ == '__main__':
    flow = Enrollment()
    for line in sys.stdin:
        try:
            reply = flow.step(**json.loads(line))
        except EnrollmentError as exc:
            reply = dict(stage='sms' if flow.stage == 'sms' else 'restart', message=str(exc))
        except Exception:
            reply = dict(stage='restart', message='账号中心未返回有效结果，请检查网络与绑定状态。')
        print(json.dumps(reply), flush=True)
        if reply['stage'] in ('confirmed', 'restart'):
            break
