"""Bounded incremental review plan for explicitly saved owner archive records.

No automatic history import, model API, scheduler, or content reading. Dot prepares
a draft after the owner selects sources; the existing note_save contract persists
only confirmed wording and validated provenance.
"""
from datetime import date
import hashlib
import json
import re


def summary_plan(vault, scope, source_from_date_utc, source_to_date_utc,
                 confirmed_by_owner, limit=10):
    from vault_runtime import _error
    if confirmed_by_owner is not True:
        raise _error("vault_owner_confirmation_required")
    try:
        if not all(isinstance(x, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", x)
                   for x in (source_from_date_utc, source_to_date_utc)):
            raise ValueError
        start, end = map(date.fromisoformat, (source_from_date_utc, source_to_date_utc))
        if not 0 <= (end-start).days <= 6:
            raise ValueError
    except ValueError:
        raise _error("vault_summary_invalid_date_range") from None
    if type(limit) is not int or not 1 <= limit <= 10:
        raise _error("vault_invalid_limit")
    with vault.db() as db:
        db.execute("BEGIN")
        covered = set()
        discarded = set()
        for row in db.execute("SELECT source_refs, trashed FROM notes WHERE owner_scope=?", (scope,)):
            for ref in json.loads(row["source_refs"]):
                if row["trashed"]:
                    # Trashing a note must not cause scheduled review to resurface it.
                    discarded.add(ref["vault_id"])
                else:
                    covered.add((ref["vault_id"], ref["revision"], ref["sha256"]))
        batch = []
        for row in db.execute("""SELECT * FROM items WHERE owner_scope=? AND trashed=0
                              AND day BETWEEN ? AND ? ORDER BY day,created_at,id""",
                              (scope, start.isoformat(), end.isoformat())):
            if row["id"] in discarded or (row["id"], row["revision"], row["digest"]) in covered:
                continue
            batch.append(vault.metadata(row))
            if len(batch) > limit:
                break
        candidates = batch[:limit]
    refs = [{"vault_id": x["vault_id"], "expected_revision": x["revision"]} for x in candidates]
    # Stable for unmodified candidate set, regardless of caller/retry time.
    identity = [scope, [(x["vault_id"], x["revision"], x["sha256"]) for x in candidates]]
    note_id = "summary_" + hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return {"status": "review_needed" if candidates else "nothing_new",
            "source_from_date_utc": start.isoformat(), "source_to_date_utc": end.isoformat(),
            "candidates": candidates, "more": len(batch) > limit,
            "suggested_note_id": note_id if candidates else None,
            "sources": refs, "expected_revision": 0,
            "provenance": "metadata_only_not_a_summary",
            "requires_owner_confirmation_before_content_read_and_note_save": True}
