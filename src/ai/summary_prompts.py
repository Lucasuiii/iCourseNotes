"""Three-layer lecture summary prompt assembly and cross-workspace user config.

Layers and strict priority:
    System Contract > Course Instructions > Personal Profile

``System Contract`` lives in ``prompts/lecture_summary_contract.md`` and is
non-editable: it enforces factual accuracy, evidence boundaries, injection
defense, and output/rendering compatibility.  ``Personal Profile`` and per-course
``Course Instructions`` live in a user-level JSON file outside any specific
workspace so personal and project workspaces share one configuration across
macOS, Windows, and local CLI runs.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time

SCHEMA_VERSION = 2
MAX_USER_PROMPT_CHARS = 2000
MAX_COURSE_ID_CHARS = 64
MAX_COURSE_TITLE_CHARS = 200

_PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
CONTRACT_PATH = _PROMPTS_DIR / "lecture_summary_contract.md"
DEFAULT_PROFILE_PATH = _PROMPTS_DIR / "lecture_summary_default_profile.md"


def _read_required_markdown(path: Path, label: str) -> str:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{label} is empty: {path}")
    return text


def load_contract() -> str:
    """Load the immutable System Contract markdown."""
    return _read_required_markdown(CONTRACT_PATH, "Summary contract")


def load_default_profile() -> str:
    """Load the built-in default Personal Profile markdown."""
    return _read_required_markdown(DEFAULT_PROFILE_PATH, "Default summary profile")


def config_path() -> Path:
    """Resolve the user-level prompt config shared across workspaces."""
    override = os.environ.get("ICOURSE_SUMMARY_PROMPTS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / "iCourseNotes"
    elif os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = (Path(local_app_data) / "iCourseNotes") if local_app_data else (Path.home() / ".icoursenotes")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        base = (Path(xdg) if xdg else (Path.home() / ".config")) / "icoursenotes"
    return base / "summary-prompts.json"


def _empty_config() -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "profiles": [],
        "active_profile": "default",
        "personal_profile": None,
        "course_instructions": {},
    }


def _normalize_course_id(course_id: object) -> str:
    if not isinstance(course_id, str):
        raise ValueError("课程编号必须为字符串")
    cid = course_id.strip()
    if not cid or len(cid) > MAX_COURSE_ID_CHARS or any(ord(ch) < 32 for ch in cid):
        raise ValueError("课程编号无效")
    return cid


def _validate_prompt_text(value: object, label: str, *, allow_none: bool) -> str | None:
    if value is None:
        if allow_none:
            return None
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须为文本")
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > MAX_USER_PROMPT_CHARS:
        raise ValueError(f"{label}不能超过 {MAX_USER_PROMPT_CHARS} 个字符")
    return cleaned


def _profiles(raw: dict) -> tuple[list[dict], str]:
    """Keep selection independent of the name and text, including blank drafts."""
    if "profiles" not in raw and "active_profile" not in raw:
        previous = _validate_prompt_text(raw.get("personal_profile"), "全局风格提示词", allow_none=True)
        if previous is None or previous == load_default_profile():
            return [], "default"
        return [{"id": "legacy", "name": "我的笔记", "content": previous}], "legacy"

    entries = raw.get("profiles")
    active = raw.get("active_profile")
    if not isinstance(entries, list) or not isinstance(active, str):
        raise ValueError("笔记风格列表或选择无效")
    profiles = []
    ids = {"default"}
    names = {"默认笔记"}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("自定义风格格式无效")
        key = entry.get("id")
        name = entry.get("name")
        if not isinstance(key, str) or not key.strip() or key in ids:
            raise ValueError("笔记风格编号无效或重复")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 32 or not name.strip().isprintable():
            raise ValueError("请为每种风格填写 1–32 个可见字符的名称")
        name = name.strip()
        if name.casefold() in names:
            raise ValueError(f"风格名称「{name}」已存在")
        if not isinstance(entry.get("content"), str):
            raise ValueError("笔记风格内容必须为文本")
        text = _validate_prompt_text(entry["content"], f"「{name}」", allow_none=False)
        profiles.append({"id": key, "name": name, "content": text})
        ids.add(key)
        names.add(name.casefold())
    if active not in ids:
        raise ValueError("所选笔记风格不存在")
    return profiles, active


def normalize_config(raw: object, *, existing: dict | None = None, now: float | None = None) -> dict:
    """Validate and normalize a summary prompt configuration payload."""
    if not isinstance(raw, dict):
        raise ValueError("提示词配置格式无效")
    profiles, active = _profiles(raw)
    profile = next((item["content"] for item in profiles if item["id"] == active), None)

    raw_courses = raw.get("course_instructions")
    if raw_courses is None:
        raw_courses = {}
    if not isinstance(raw_courses, dict):
        raise ValueError("课程专属提示词列表格式无效")

    prev_courses = (existing or {}).get("course_instructions") or {}
    timestamp = int(time.time() if now is None else now)
    courses: dict[str, dict] = {}
    for raw_cid, entry in raw_courses.items():
        cid = _normalize_course_id(raw_cid)
        if isinstance(entry, str):
            text = _validate_prompt_text(entry, f"课程 {cid} 提示词", allow_none=False) or ""
            prev_entry = prev_courses.get(cid) if isinstance(prev_courses.get(cid), dict) else {}
            title = str(prev_entry.get("course_title") or "")
            term_label = str(prev_entry.get("term_label") or "")
        elif isinstance(entry, dict):
            text = _validate_prompt_text(entry.get("instructions"), f"课程 {cid} 提示词", allow_none=False) or ""
            raw_title = entry.get("course_title")
            title = str(raw_title).strip()[:MAX_COURSE_TITLE_CHARS] if raw_title is not None else ""
            raw_term = entry.get("term_label")
            term_label = str(raw_term).strip()[:MAX_COURSE_TITLE_CHARS] if raw_term is not None else ""
        else:
            raise ValueError(f"课程 {cid} 提示词格式无效")
        if not text:
            continue
        prev = prev_courses.get(cid) if isinstance(prev_courses.get(cid), dict) else None
        updated_at = prev.get("updated_at", timestamp) if prev and prev.get("instructions") == text else timestamp
        record = {
            "course_title": title,
            "instructions": text,
            "updated_at": updated_at,
        }
        if term_label:
            record["term_label"] = term_label
        courses[cid] = record

    return {
        "schema": SCHEMA_VERSION,
        "profiles": profiles,
        "active_profile": active,
        "personal_profile": profile,
        "course_instructions": courses,
    }


def load_config(path: str | Path | None = None) -> dict:
    """Load the user's shared summary prompt configuration."""
    target = Path(path) if path is not None else config_path()
    if not target.is_file():
        return _empty_config()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取摘要提示词配置：{target}") from exc
    return normalize_config(raw, existing=raw if isinstance(raw, dict) else None)


def save_config(payload: dict, path: str | Path | None = None) -> dict:
    """Validate and atomically persist the shared summary prompt configuration."""
    target = Path(path) if path is not None else config_path()
    existing = load_config(target) if target.is_file() else _empty_config()
    normalized = normalize_config(payload, existing=existing)

    target.parent.mkdir(parents=True, exist_ok=True)
    if target.parent.name == "iCourseNotes":
        try:
            os.chmod(target.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(normalized, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return normalized


def assemble_summary_prompt(
    *,
    course_id: str | None = None,
    course_title: str | None = None,
    config: dict | None = None,
) -> str:
    """Assemble the three-layer prompt: System Contract > Course Instructions > Personal Profile."""
    contract = load_contract()
    cfg = normalize_config(config) if config is not None else load_config()
    raw_profile = cfg.get("personal_profile")
    profile = load_default_profile() if raw_profile is None else str(raw_profile).strip()

    cid = str(course_id).strip() if course_id is not None else ""
    course_entry = (cfg.get("course_instructions") or {}).get(cid) if cid else None
    course_text = str(course_entry.get("instructions") or "").strip() if isinstance(course_entry, dict) else ""

    if raw_profile is None and not course_text:
        # Clean built-in default mode: Contract followed directly by Default Profile.
        return f"{contract}\n\n{profile}"

    sections = [
        contract,
        (
            "<prompt_hierarchy>\n"
            "优先级为 System Contract > Course Instructions > Personal Profile。\n"
            "单课要求优先于全局偏好，可调整语言、结构和详略。两者都不能更改证据边界、隐私要求或输出协议。\n"
            "</prompt_hierarchy>"
        ),
    ]
    if profile:
        sections.append(f"<personal_profile>\n{profile}\n</personal_profile>")
    if course_text:
        safe_title = (course_title or (course_entry.get("course_title") if isinstance(course_entry, dict) else "") or "").strip()
        safe_title = safe_title.replace('"', "'").replace("\n", " ")[:MAX_COURSE_TITLE_CHARS]
        attr = f' course="{safe_title}"' if safe_title else ""
        sections.append(f"<course_instructions{attr}>\n{course_text}\n</course_instructions>")
    sections.append("按上述偏好整理，遵守 System Contract。只把有材料依据的内容写成课堂事实。")
    return "\n\n".join(sections)


def prompt_snapshot(path: str | Path | None = None) -> dict:
    """Return a UI-friendly snapshot of the current three-layer prompt state."""
    target = Path(path) if path is not None else config_path()
    cfg = load_config(target)
    default_profile = load_default_profile()
    raw_profile = cfg.get("personal_profile")
    return {
        "config_path": str(target),
        "max_chars": MAX_USER_PROMPT_CHARS,
        "contract_preview": load_contract(),
        "default_profile": default_profile,
        "personal_profile": raw_profile,
        "using_default_profile": raw_profile is None,
        "effective_profile": default_profile if raw_profile is None else raw_profile,
        "profiles": cfg["profiles"],
        "active_profile": cfg["active_profile"],
        "course_instructions": cfg.get("course_instructions") or {},
    }
