"""Local PDF references and encrypted, reversible reading editions."""
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import base64
import re

from scripts.local_history.storage import Store
from src.ai.desktop_api import Client
from src.ai.handouts import identity, select_pages, supplement
from windows_app.ai_services import task_service
from windows_app.settings import ClientError


def page_numbers(value):
    numbers = {}
    for part in value.replace('，', ',').split(','):
        match = re.fullmatch(r'\s*(\d{1,6})(?:\s*[-–]\s*(\d{1,6}))?\s*', part)
        if not match:
            raise ClientError('请填写页码，例如 1-3, 7。')
        first, last = int(match[1]), int(match[2] or match[1])
        if first < 1 or last < first or last-first >= 24:
            raise ClientError('每讲请选择 1–24 页。')
        numbers.update(dict.fromkeys(range(first, last+1)))
    if len(numbers) > 24:
        raise ClientError('每讲最多 24 页。')
    return list(numbers)


def digest(path):
    import hashlib
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def reference(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != '.pdf':
        raise ClientError('请选择 PDF 文件。')
    return dict(path=str(path), id=str(uuid4()), digest=digest(path))


def extract(note, plan, turn):
    from pypdf import PdfReader
    ref = plan['file']
    path = ref['path']
    if digest(path) != ref['digest']:
        raise ClientError('资料已变化，请重新添加。')
    with open(path, 'rb') as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise ClientError('请选择未加密的 PDF。')
        pages, files = _extract_pages(reader, note, plan, turn)
    if digest(path) != ref['digest']:
        raise ClientError('文件在读取期间发生变化。')
    return pages, files


def _extract_pages(reader, note, plan, turn):
    ref = plan['file']
    numbers = plan['numbers']
    if not numbers:
        if len(reader.pages) > 2000:
            raise ClientError('超过 2000 页，请手动选页。')
        candidates = []
        for i in range(len(reader.pages)):
            text = reader.pages[i].extract_text().strip()
            if text:
                candidates.append(dict(id=ref['id'], number=i+1, text=' '.join(text.split())[:4096]))
        numbers = [p['number'] for p in select_pages(note, candidates, turn)]
    files, pages = {}, []
    for i, number in enumerate(numbers, 1):
        if number > len(reader.pages):
            raise ClientError('页码超过 PDF 总页数。')
        if plan['textOnly']:
            data = reader.pages[number-1].extract_text().strip().encode()
            if not data:
                raise ClientError('未提取到文字，请手动选页并关闭纯文字模式。')
            files[f'page-{i}.txt'] = data
        else:
            files[f'page-{i}.jpg'] = render_page(ref['path'], number)
        if sum(map(len, files.values())) > 32*1024*1024:
            raise ClientError('选取内容超过 32 MB。')
        pages.append(dict(id=ref['id'], number=number, digest=ref['digest']))
    return pages, files


def render_page(path, number):
    """Render a 1-indexed PDF page to JPEG bytes without hard-requiring PySide6."""
    try:
        import pypdfium2 as pdfium  # type: ignore
    except ImportError:
        pdfium = None

    if pdfium is not None:
        from io import BytesIO
        try:
            doc = pdfium.PdfDocument(path)
        except Exception:
            raise ClientError('无法打开 PDF。') from None
        try:
            if number < 1 or number > len(doc):
                raise ClientError('PDF 页面编号无效。')
            page = doc[number - 1]
            try:
                width, height = page.get_size()
                if width <= 0 or height <= 0:
                    raise ClientError('PDF 页面尺寸无效。')
                scale = 1800 / max(width, height)
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil().convert('RGB')
                finally:
                    close_bmp = getattr(bitmap, 'close', None)
                    if callable(close_bmp):
                        close_bmp()
                buf = BytesIO()
                image.save(buf, format='JPEG', quality=85)
                return buf.getvalue()
            finally:
                page.close()
        except ClientError:
            raise
        except Exception:
            raise ClientError('无法渲染讲义页。') from None
        finally:
            doc.close()

    try:
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize
        from PySide6.QtPdf import QPdfDocument
    except ImportError:
        raise ClientError('当前环境缺少 PDF 渲染后端（请安装 pypdfium2 或改用仅文字模式）。') from None

    pdf = QPdfDocument(None)
    try:
        if pdf.load(path) != QPdfDocument.Error.None_:
            raise ClientError('无法打开 PDF。')
        size = pdf.pagePointSize(number-1)
        if size.isEmpty():
            raise ClientError('PDF 页面尺寸无效。')
        scale = 1800 / max(size.width(), size.height())
        image = pdf.render(number-1, QSize(round(size.width()*scale), round(size.height()*scale)))
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, 'JPEG', 85):
            raise ClientError('无法渲染讲义页。')
        return bytes(data)
    finally:
        pdf.close()


def destination(service):
    return {k: service.get(k) for k in ('id', 'kind', 'base', 'model', 'effort')}


class Materials:
    def __init__(self, root, key):
        self.store = Store(root/'materials', key)

    def references(self):
        return self.store.read('references.enc') if self.store.exists('references.enc') else {}

    def save(self, course, files):
        refs = self.references()
        refs[course] = files
        self.store.save('references.enc', refs)

    @staticmethod
    def name(note_id):
        return sha256(note_id.encode()).hexdigest()+'.enc'

    def restore(self, note_id):
        (self.store.root/self.name(note_id)).unlink(missing_ok=True)

    def display(self, note):
        name = self.name(note['id'])
        if self.store.exists(name):
            try:
                edition = self.store.read(name)
            except FileNotFoundError:
                return note
            if all(edition[k] == v for k, v in identity(note).items()):
                return dict(note, summary=edition['summary'], summary_model=edition['summary_model'],
                            handout_edition=True, handout_citations=edition['citations'])
        return note

    def generate(self, controller, note_id, plan):
        note = controller.read_note(note_id)
        course = str(note['course_id'])
        if course != plan['course'] or plan['file'] not in self.references().get(course, []):
            raise ClientError('课程资料已变化。')
        service = task_service(controller.work.load().get('ai', {}), 'handout')
        if destination(service) != plan['api']:
            raise ClientError('润色模型或地址已变化，请重新确认。')

        def turn(prompt, files, timeout):
            content = [dict(type='text', text=prompt)]
            for name, data in (files or {}).items():
                if name.endswith('.txt'):
                    content.append(dict(type='text', text=name+'\n'+data.decode()))
                else:
                    url = 'data:image/jpeg;base64,' + base64.b64encode(data).decode()
                    content.extend([dict(type='text', text=name), dict(type='image_url', image_url=dict(url=url))])
            if all(item['type'] == 'text' for item in content):
                content = '\n\n'.join(item['text'] for item in content)
            try:
                result = Client(service).create(model=service['model'], messages=[dict(role='user', content=content)],
                                                timeout=timeout, max_tokens=8192 if files else 2048)
                return result.choices[0].message.content
            except Exception:
                raise ClientError('润色服务请求失败，请检查模型、登录及图片支持。') from None

        pages, files = extract(note, plan, turn)
        edition = supplement(note, dict(plan, pages=pages, model=service['model']), files, turn)
        if identity(controller.read_note(note_id)) != identity(note):
            raise ClientError('原文已变化，请重新选择课次。')
        self.store.save(self.name(note_id), edition)
