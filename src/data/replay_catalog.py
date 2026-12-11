"""Small, versioned projection of the database used by desktop replay scans."""
from dataclasses import dataclass
import json


INDEX_KEY = 'replay_catalog'
_SUBSCRIPTION_KEYS = ('subscribed_course_ids', 'course_ids')


def read_catalog(conn):
    """Read only the fields needed to decide whether a replay is a candidate."""
    subscriptions = dict(conn.execute(
        "SELECT key, value FROM meta WHERE key IN (?, ?)", _SUBSCRIPTION_KEYS))
    lectures = [
        [str(sid), str(cid), bool(summary), bool(deleted)]
        for sid, cid, summary, deleted in conn.execute(
            "SELECT sub_id, course_id, COALESCE(summary <> '', 0), COALESCE(deleted_at <> '', 0) "
            "FROM lectures ORDER BY sub_id")
    ]
    return {'version': 1, 'subscriptions': subscriptions, 'lectures': lectures}


@dataclass(frozen=True)
class ReplayState:
    course_id: str
    has_summary: bool
    deleted: bool


@dataclass(frozen=True)
class ReplayCatalog:
    subscriptions: dict[str, str]
    lectures: dict[str, ReplayState]

    @classmethod
    def from_index(cls, data):
        if not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1:
            raise ValueError('Unsupported replay catalog version')
        subscriptions = data.get('subscriptions')
        rows = data.get('lectures')
        if (not isinstance(subscriptions, dict) or not isinstance(rows, list)
                or any(key not in _SUBSCRIPTION_KEYS or not isinstance(value, str)
                       for key, value in subscriptions.items())):
            raise ValueError('Invalid replay catalog')
        lectures = {}
        for row in rows:
            if (not isinstance(row, list) or len(row) != 4
                    or not isinstance(row[0], str) or not isinstance(row[1], str)
                    or type(row[2]) is not bool or type(row[3]) is not bool or row[0] in lectures):
                raise ValueError('Invalid replay catalog lecture')
            sid, cid, has_summary, deleted = row
            lectures[sid] = ReplayState(cid, has_summary, deleted)
        return cls(subscriptions, lectures)


def parse_course_ids(raw):
    raw = raw.strip()
    values = json.loads(raw) if raw.startswith('[') else raw.split(',')
    return [str(cid).strip() for cid in values if str(cid).strip()]
