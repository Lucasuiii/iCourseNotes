"""Read the signed-in student's iCourse calendar, never the campus-wide catalogue."""
from datetime import datetime
from zoneinfo import ZoneInfo
import re


def terms(today=None):
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    year = today.year - (today.month == 1)
    current = 2 * year + int(today.month >= 8 or today.month == 1)
    return [(n // 2, 'fall' if n % 2 else 'spring') for n in range(current, current - 6, -1)]


def my_courses(vpn, offset=0):
    from src.runtime.config import ICOURSE_BASE
    if type(offset) is not int or not 0 <= offset < 6:
        raise ValueError('invalid_term')
    year, season = terms()[offset]
    months = range(8, 14) if season == 'fall' else range(2, 8)
    rows = {}
    for month in months:
        period = f'{year + (month == 13)}-{1 if month == 13 else month}'
        response = vpn.get(ICOURSE_BASE + '/courseapi/v2/course-live/get-my-course-month',
                           params={'month': period}, timeout=12)
        response.raise_for_status()
        body = response.json()
        if str(body.get('code')) not in ('0', '200') or 'list' not in body:
            raise ValueError('calendar_unavailable')
        days = body['list'] or []
        if not isinstance(days, list):
            raise ValueError('unexpected_calendar')
        for day in days:
            for lesson in day.get('course') or []:
                cid = str(lesson.get('course_id') or lesson.get('id') or '')
                title = str(lesson.get('title') or lesson.get('course_title') or '').strip()
                if not re.fullmatch('[0-9]{1,12}', cid) or not title:
                    raise ValueError('unexpected_course')
                row = rows.setdefault(cid, dict(id=cid, title=title, teacher=str(
                    lesson.get('realname') or lesson.get('lecturer_name') or ''), sessions=set()))
                if lesson.get('sub_id'):
                    row['sessions'].add(str(lesson['sub_id']))
    for row in rows.values():
        row['count'] = len(row.pop('sessions'))
    return sorted(rows.values(), key=lambda item: (item['title'], item['id']))
