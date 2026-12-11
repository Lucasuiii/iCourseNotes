"""Open an authenticated frontend selection and emit shell-safe environment values."""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shlex
import sys
import time

import requests
from pathlib import Path
from urllib.parse import quote

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.data.crypto_box import decrypt


_REQUEST_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
MAX_AGE_SECONDS = 24 * 60 * 60
CLOCK_SKEW_SECONDS = 5 * 60
_SECONDS_PER_DAY = 24 * 60 * 60
_TAGS_PREFIX = "tags/icourse-action-requests/"
_REPO_RE = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")
_ID_LIST_RE = re.compile(r"^[A-Za-z0-9._:-]+(?:,[A-Za-z0-9._:-]+)*$")


def _validated_id_list(value: object, *, required: bool) -> str:
    text = str(value or "").strip()
    if not text:
        if required:
            raise ValueError("required selection is empty")
        return ""
    if len(text) > 10000 or not _ID_LIST_RE.fullmatch(text):
        raise ValueError("selection has an invalid format")
    return text


def parse_request(kind: str, request_id: str, envelope: str) -> dict[str, str]:
    if not _REQUEST_ID_RE.fullmatch(request_id or ""):
        raise ValueError("request ID has an invalid format")
    try:
        payload = json.loads(envelope)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("private request is missing or invalid") from exc
    if not isinstance(payload, dict) or payload.get("request_id") != request_id:
        raise ValueError("private request does not match this workflow run")

    course_ids = _validated_id_list(payload.get("course_ids"), required=True)
    sub_ids = _validated_id_list(payload.get("sub_ids"), required=False)
    if kind == "single-run":
        return {"COURSE_IDS": course_ids}
    if kind == "export":
        return {
            "EXPORT_COURSE_ID": course_ids,
            "EXPORT_SUB_IDS": sub_ids,
        }
    if kind == "delete":
        return {
            "COURSE_IDS_INPUT": course_ids,
            "SUB_IDS_INPUT": sub_ids,
        }
    raise ValueError("unknown private request kind")


def open_request(kind: str, request_id: str, ciphertext: str, key: str,
                 repository: str, option: str = "", *, now: int | None = None) -> tuple[dict[str, str], int]:
    if not _REQUEST_ID_RE.fullmatch(request_id or ""):
        raise ValueError("request ID has an invalid format")
    if not _REPO_RE.fullmatch(repository) or len(key) < 32 or not 1 <= len(ciphertext) <= 54000:
        raise ValueError("private request or workflow configuration is missing or invalid")
    aad = f"actions-request-v2:{repository.lower()}:{kind}:{request_id}:{option}".encode()
    try:
        blob = base64.b64decode(ciphertext, validate=True)
        envelope = decrypt(blob, key, aad=aad, require_authenticated=True).decode()
        values = parse_request(kind, request_id, envelope)
        issued_at = json.loads(envelope).get("issued_at")
    except (binascii.Error, ValueError) as exc:
        raise ValueError("private request authentication or validation failed") from exc

    now = int(time.time()) if now is None else now
    if type(issued_at) is not int or not now - MAX_AGE_SECONDS <= issued_at <= now + CLOCK_SKEW_SECONDS:
        raise ValueError("private request expired or has an invalid timestamp")
    return values, issued_at


def _prune_receipts(session, endpoint: str, now: int) -> None:
    try:
        result = session.get(f"{endpoint}/matching-refs/{_TAGS_PREFIX}", timeout=5, allow_redirects=False)
        if result.status_code != 200:
            return
        cutoff = (now - 2 * MAX_AGE_SECONDS) // _SECONDS_PER_DAY
        removed = 0
        for entry in result.json():
            ref = entry.get("ref", "")
            match = re.fullmatch(rf"refs/{_TAGS_PREFIX}(\d+)/([0-9a-f-]+)", ref)
            if not match or not _REQUEST_ID_RE.fullmatch(match[2]) or int(match[1]) >= cutoff:
                continue
            response = session.delete(f"{endpoint}/refs/{ref.removeprefix('refs/')}",
                                      timeout=5, allow_redirects=False)
            if response.status_code not in (204, 404):
                break
            removed += 1
            if removed >= 10:
                break
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        # Old receipts cannot make a new, successfully claimed request unsafe.
        return


def claim_request(repository: str, request_id: str, issued_at: int, *,
                  token: str, default_branch: str, api_url: str) -> None:
    """Create a receipt before emitting selection data. Only a confirmed create authorizes execution."""
    if not token or not default_branch:
        raise ValueError("private request ledger is not configured")
    endpoint = f"{api_url.rstrip('/')}/repos/{repository}/git"
    ref = f"{_TAGS_PREFIX}{issued_at // _SECONDS_PER_DAY}/{request_id}"
    with requests.Session() as session:
        session.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        try:
            # The job token can tag the default branch head without needing permission
            # to write workflow files from another branch or an older dispatched SHA.
            branch_ref = quote(default_branch, safe="/")
            head = session.get(f"{endpoint}/ref/heads/{branch_ref}", timeout=5, allow_redirects=False)
            if head.status_code != 200:
                raise ValueError("private request ledger could not resolve the default branch")
            commit_sha = head.json().get("object", {}).get("sha", "")
            if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
                raise ValueError("invalid default branch revision for private request ledger")
            response = session.post(f"{endpoint}/refs", json={"ref": f"refs/{ref}", "sha": commit_sha},
                                    timeout=10, allow_redirects=False)
            if response.status_code in (409, 422):
                existing = session.get(f"{endpoint}/ref/{ref}", timeout=5, allow_redirects=False)
                if existing.status_code == 200:
                    raise ValueError("private request was already claimed; inspect its previous run")
            if response.status_code != 201:
                raise ValueError("private request could not be claimed")
        except requests.RequestException:
            raise ValueError("private request claim outcome is unknown; inspect the previous run") from None
        _prune_receipts(session, endpoint, int(time.time()))


def main() -> int:
    if len(sys.argv) != 3:
        print("error: expected request kind and request ID", file=sys.stderr)
        return 2
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    try:
        values, issued_at = open_request(
            sys.argv[1], sys.argv[2], os.environ.get("PRIVATE_ACTION_CIPHERTEXT", ""),
            os.environ.get("DB_ENCRYPTION_KEY", "").strip(), repository,
            os.environ.get("PRIVATE_REQUEST_OPTION", ""),
        )
        claim_request(
            repository, sys.argv[2], issued_at,
            token=os.environ.get("PRIVATE_REQUEST_TOKEN", ""),
            default_branch=os.environ.get("PRIVATE_REQUEST_BRANCH", ""),
            api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    for name, value in values.items():
        print(f"export {name}={shlex.quote(value)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
