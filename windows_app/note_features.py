"""Search and export helpers for the shared offline note reader."""
from __future__ import annotations

from datetime import date
import re
import base64
import hashlib
import unicodedata
from pathlib import Path


def normalize(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def lecture_label(row):
    raw = str(row.get('date') or '')
    title = str(row.get('title') or '').strip()
    try:
        day = date.fromisoformat(raw)
    except ValueError:
        return title or raw or '未命名笔记'
    prefix = f'{day.month}月{day.day}日'
    topic = title.removeprefix(raw).removeprefix(prefix).strip()
    return f'{prefix}  {topic}'.rstrip()


def search_notes(controller, rows, query):
    """Read the real local library; report inaccessible notes instead of hiding failures."""
    needle = normalize(query)
    found, omitted = [], 0
    if not needle:
        return found, omitted
    for row in rows:
        metadata = lecture_label(row) + ' ' + ' '.join(str(row.get(k) or '') for k in ('title', 'course_title', 'date', 'term_label'))
        try:
            note = getattr(controller, 'display_note', controller.read_note)(row['id'])
            candidates = [('摘要', note.get('summary', '')), ('转录', note.get('transcript', ''))]
            if needle in normalize(metadata):
                found.append((row['id'], '')); continue
            for kind, text in candidates:
                # Preserve an informative excerpt even when Unicode normalization changes offsets.
                text = str(text or '')
                idx = normalize(text).find(needle)
                if idx >= 0:
                    excerpt = ' '.join(text.split())
                    found.append((row['id'], kind + ' · ' + excerpt[max(0, idx-30):idx+len(query)+50])); break
        except Exception:
            omitted += 1
            if needle in normalize(metadata): found.append((row['id'], ''))
    return found, omitted


def unique_path(directory, note, suffix, used):
    title = ' · '.join(str(note.get(k) or '') for k in ('date', 'course_title', 'title')).strip(' ·') or '笔记'
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title)[:130].strip(' .') or '笔记'
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]', title.split('.')[0], flags=re.IGNORECASE):
        title = '_'+title
    name = title + suffix
    i = 2
    while name.casefold() in used or (Path(directory) / name).exists():
        name = f'{title} ({i}){suffix}'; i += 1
    used.add(name.casefold())
    return Path(directory) / name


def write_markdown(note, path, *, annotations=None, include_annotations=True, include_transcript=False):
    from scripts.local_history.annotations import append_markdown_annotations
    from src.pipeline.summary_figures import FIGURE_REF

    path = Path(path)
    figures = {figure['id']: figure for figure in (note.get('figures') or {}).get('figures', [])}

    def replace(match):
        caption, ident = match.groups()
        figure = figures.get(ident)
        if not figure:
            return caption
        data = base64.b64decode(figure['data'], validate=True)
        if hashlib.sha256(data).hexdigest() != ident:
            raise ValueError('Figure contents do not match their identifier')
        assets = path.parent/'figures'
        assets.mkdir(exist_ok=True)
        asset = assets/(ident+'.jpg')
        if not asset.exists():
            asset.write_bytes(data)
        elif asset.read_bytes() != data:
            raise ValueError('An exported figure with this name already exists')
        return f'![{caption}](figures/{asset.name})'

    summary = FIGURE_REF.sub(replace, note['summary'])
    output = summary + '\n'
    if include_transcript and note.get('transcript'):
        output += '\n## 课堂整理转录\n\n' + note['transcript'] + '\n'
    if include_annotations and annotations:
        output = append_markdown_annotations(output, annotations)
    path.write_text(output, encoding='utf-8')


def export_markdown_batch(
    controller,
    note_ids,
    directory,
    *,
    include_annotations=True,
    handouts=True,
    images=True,
    transcript=False,
):
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    used = set()
    exported = []
    for nid in note_ids:
        note = export_payload(controller, str(nid), handouts=handouts, images=images, transcript=transcript)
        note_for_name = dict(note)
        note_for_name['date'] = note.get('date') or note.get('lecture_date') or ''
        target = unique_path(out_dir, note_for_name, '.md', used)
        anns = controller.annotations_for_note(str(nid), note) if include_annotations else []
        write_markdown(
            note,
            target,
            annotations=anns,
            include_annotations=include_annotations,
            include_transcript=transcript,
        )
        exported.append(str(target))
    return exported


def export_payload(controller, note_id, *, handouts=True, images=True, transcript=False):
    read = getattr(controller, 'display_note', controller.read_note) if handouts else controller.read_note
    note = dict(read(note_id))
    if not images:
        from src.pipeline.summary_figures import FIGURE_REF
        note['summary'] = FIGURE_REF.sub('', note['summary'])
        note.pop('figures', None)
        note.pop('summary_figures', None)
    if not transcript:
        note.pop('transcript', None)
    return note


def merge_pdf(entries, destination):
    from pypdf import PdfWriter
    import tempfile
    target = Path(destination)
    with PdfWriter() as writer:
        for note, path in entries:
            writer.append(path, outline_item=lecture_label(note))
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
            staged = Path(temp.name)
        try:
            writer.write(str(staged))
            staged.replace(target)
        finally:
            staged.unlink(missing_ok=True)
