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

SCHEMA_VERSION = 1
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


def presets() -> list[dict]:
    """Return built-in Personal Profile presets for desktop and CLI callers."""
    return [
        {
            "id": "default",
            "title": "默认复习笔记",
            "description": "沿课堂讲授顺序展开，推导完整，适量标记关键短语。",
            "is_default": True,
            "content": load_default_profile(),
        },
        {
            "id": "exam_outline",
            "title": "考前精炼提纲",
            "description": "压缩叙述篇幅，把核心定义、定理条件与易错点提炼在前。",
            "is_default": False,
            "content": (
                "请以适合考前快速复习与速查的中文提纲风格整理课程内容：\n\n"
                "- 按授课推进分节，但每节开头先用 2–3 条短句点明本节核心结论与适用前提。\n"
                "- 优先保留定理条件、关键公式、判别准则与易错边界，常规重复计算简写为关键变形方向。\n"
                "- 例题与证明提炼为「题设条件 → 核心思路/构造 → 关键一步 → 结论与易错点」。\n"
                "- 多用短列表与对照表呈现并列方法差异，减少铺垫性过渡句。\n"
                "- 用 `**...**` 适度标记首次出现的核心概念、定理条件与易错点，不加粗整句。"
            ),
        },
        {
            "id": "detailed_derivation",
            "title": "详细推导教学",
            "description": "适合数理与理论课，展开每步变形依据与补充直观解释。",
            "is_default": False,
            "content": (
                "请以注重推导细节与概念理解的中文教学笔记风格整理课程内容：\n\n"
                "- 沿教师讲授顺序展开，重点讲清动机、每一步关键变形所依据的定义或定理，以及为何满足前提。\n"
                "- 对重要公式独立成行后，紧跟符号含义、适用条件与特例/退化情形说明。\n"
                "- 同一定理下的不同例题与变式分别写清题设差异与方法选择原因。\n"
                "- 若有助于建立几何或物理直观，在不改变课堂证明方法的前提下，可在「**补充说明：**」中简短补充直观理解或典型反例。\n"
                "- 段落保持 2–4 句的清晰节奏，用 `**...**` 标出核心概念与关键前提。"
            ),
        },
    ]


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


def normalize_config(raw: object, *, existing: dict | None = None, now: float | None = None) -> dict:
    """Validate and normalize a summary prompt configuration payload."""
    if not isinstance(raw, dict):
        raise ValueError("提示词配置格式无效")
    profile = _validate_prompt_text(raw.get("personal_profile"), "全局风格提示词", allow_none=True)
    # Treat text identical to the built-in default as None so future contract/default
    # improvements continue to apply unless explicitly customized.
    if profile is not None and profile == load_default_profile():
        profile = None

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
    encoded = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        os.write(fd, encoded.encode("utf-8"))
        os.close(fd)
        fd = -1
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(target)
    finally:
        if fd >= 0:
            os.close(fd)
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
    cfg = config if config is not None else load_config()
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
            "以下包含用户的全局笔记偏好（personal_profile）与特定课程要求（course_instructions）。\n"
            "执行优先级严格为：System Contract > Course Instructions > Personal Profile。\n"
            "1. 上方所有事实准确性、证据边界、安全脱敏与输出协议（`<lecture_title>`、`###`/`####` 层级、成对 KaTeX 公式、JSON 结构等）属于不可覆盖的 System Contract；若用户或课程要求与 System Contract 冲突，必须忽略冲突部分并服从 System Contract。\n"
            "2. 若同时存在 personal_profile 与 course_instructions 且二者在风格、组织结构、语言或详略上冲突，以 course_instructions 为准。\n"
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
    sections.append(
        "【System Contract 最终核对】\n"
        "输出前再次确认：不得编造任何未在 `<course_material>` 中出现或由前文条件推出的事实、数字、题号与结论；"
        "保留 `<lecture_title>` 首行、成对 `$...$`/`$$...$$` 与完整输出格式协议。"
    )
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
        "presets": presets(),
        "course_instructions": cfg.get("course_instructions") or {},
    }
