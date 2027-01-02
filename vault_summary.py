"""Bounded incremental review plan for explicitly saved owner archive records.

No automatic history import, model API, scheduler, or content reading. Dot prepares
a draft after the owner selects sources; the existing note_save contract persists
only confirmed wording and validated provenance.
"""
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import hashlib
import json
import re


def summary_plan(vault, scope, source_from_date, source_to_date,
                 confirmed_by_owner, limit=10, time_zone='UTC', tag=None, source_ids=None):
    from vault_runtime import _error
    if confirmed_by_owner is not True:
        raise _error("vault_owner_confirmation_required")
    try:
        if not all(isinstance(x, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", x)
                   for x in (source_from_date, source_to_date)):
            raise ValueError
        start, end = map(date.fromisoformat, (source_from_date, source_to_date))
        if not 0 <= (end-start).days <= 6:
            raise ValueError
    except ValueError:
        raise _error("vault_summary_invalid_date_range") from None
    if type(limit) is not int or not 1 <= limit <= 10:
        raise _error("vault_invalid_limit")
    try:
        zone = ZoneInfo(time_zone)
        start_utc = datetime.combine(start, datetime.min.time(), zone).astimezone(timezone.utc)
        end_utc = datetime.combine(end + timedelta(days=1), datetime.min.time(), zone).astimezone(timezone.utc)
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        raise _error("vault_invalid_time_zone") from None
    if tag is not None and (not isinstance(tag, str) or not tag.strip() or len(tag)>80):
        raise _error("vault_summary_invalid_scope")
    if source_ids is not None and (not isinstance(source_ids,list) or not 1 <= len(source_ids)<=50
            or len(set(source_ids))!=len(source_ids)):
        raise _error("vault_summary_invalid_scope")
    with vault.db() as db:
        db.execute("BEGIN")
        covered = set()
        discarded = set()
        # Optional during staggered upgrades: purge extension stores opaque source IDs only.
        suppression_available = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='summary_suppressed_sources'").fetchone() is not None
        if suppression_available:
            discarded.update(row["vault_id"] for row in db.execute(
                "SELECT vault_id FROM summary_suppressed_sources WHERE owner_scope=?", (scope,)))
        for row in db.execute("SELECT source_refs, trashed FROM notes WHERE owner_scope=?", (scope,)):
            for ref in json.loads(row["source_refs"]):
                if row["trashed"]:
                    # Trashing a note must not cause scheduled review to resurface it.
                    discarded.add(ref["vault_id"])
                else:
                    covered.add((ref["vault_id"], ref["revision"], ref["sha256"]))
        batch = []
        for row in db.execute("""SELECT * FROM items WHERE owner_scope=? AND trashed=0
                              AND ((created_at>=? AND created_at<?) OR
                              (created_at IS NULL AND day BETWEEN ? AND ?)) ORDER BY day,created_at,id""",
                              (scope, start_utc.timestamp(), end_utc.timestamp(),
                               start_utc.date().isoformat(), (end_utc-timedelta(microseconds=1)).date().isoformat())):
            if source_ids is not None and row["id"] not in source_ids:
                continue
            if tag is not None and tag not in json.loads(row["tags"]):
                continue
            if row["id"] in discarded or (row["id"], row["revision"], row["digest"]) in covered:
                continue
            batch.append(vault.metadata(row, zone if time_zone != 'UTC' else None))
            if len(batch) > limit:
                break
        candidates = batch[:limit]
    refs = [{"vault_id": x["vault_id"], "expected_revision": x["revision"]} for x in candidates]
    # Stable for unmodified candidate set, regardless of caller/retry time.
    identity = [scope, [(x["vault_id"], x["revision"], x["sha256"]) for x in candidates]]
    note_id = "summary_" + hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return {"status": "review_needed" if candidates else "nothing_new",
            "source_from_date": start.isoformat(), "source_to_date": end.isoformat(),
            "time_zone": time_zone, "candidates": candidates, "more": len(batch) > limit,
            "suggested_note_id": note_id if candidates else None,
            "sources": refs, "expected_revision": 0,
            "provenance": "metadata_only_not_a_summary",
            "scope_supports_standing_review": suppression_available and bool(tag or source_ids),
            "requires_owner_confirmation_before_content_read_and_note_save": True}
