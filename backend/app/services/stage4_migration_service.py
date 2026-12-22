"""
Stage 4 Legacy Data Migration & Quarantine Service (ADR-004).

Deterministic, idempotent, and non-destructive:
1. Audits existing rows for constraint violations and ambiguous round release states.
2. Quarantines violating/ambiguous records into `migration_stage4_quarantine` without
   deleting, guessing, or silently reassigning data.
3. Backfills `result_entries.workspace_id` from `review_rounds.workspace_id`.
4. Backfills `result_entries.row_status`:
   - `score IS NOT NULL` -> `'entered'`
   - `score IS NULL` -> `'not_started'`
5. Deterministically aligns legacy `review_rounds.result_status`:
   - Rounds currently `DRAFT` where ALL `result_entries` are `is_released = TRUE`
     (and at least 1 entry exists) -> `'PUBLISHED'` (so already-visible student results remain Published).
   - Rounds with mixed `is_released = TRUE` and `is_released = FALSE` -> quarantined as
     `AMBIGUOUS_PARTIAL_RELEASE`; round status left unchanged unless all released, and
     individual `is_released` flags are NEVER altered so nothing is hidden or accidentally exposed.
6. Backfills baseline `result_publication_snapshots` for `PUBLISHED`/`CORRECTED` rounds
   that do not yet have a snapshot, and records baseline counts cleanly.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Connection


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _insert_quarantine(
    conn: Connection,
    *,
    entity_type: str,
    entity_id: str,
    workspace_id: str | None,
    round_id: int | None,
    category: str,
    details: Dict[str, Any],
    now_iso: datetime,
) -> bool:
    existing = conn.execute(
        text(
            "SELECT id FROM migration_stage4_quarantine "
            "WHERE entity_type = :et AND entity_id = :eid AND category = :cat"
        ),
        {"et": entity_type, "eid": str(entity_id), "cat": category},
    ).fetchone()
    if existing:
        return False
    conn.execute(
        text(
            "INSERT INTO migration_stage4_quarantine "
            "(entity_type, entity_id, workspace_id, round_id, category, details, quarantined_at) "
            "VALUES (:et, :eid, :ws_id, :rid, :cat, :details, :qat)"
        ),
        {
            "et": entity_type,
            "eid": str(entity_id),
            "ws_id": workspace_id,
            "rid": round_id,
            "cat": category,
            "details": _json_dumps(details),
            "qat": now_iso,
        },
    )
    return True


def run_stage4_backfill_and_quarantine(conn: Connection) -> Dict[str, int]:
    """
    Executes Stage 4 deterministic backfill and quarantine safely and idempotently.
    Caller must run this BEFORE installing the `trg_guard_review_round_status` trigger
    and BEFORE validating `fk_result_entries_workspace_membership`.
    """
    now = datetime.now(timezone.utc)
    stats: Dict[str, int] = {
        "quarantined_missing_ws_membership": 0,
        "quarantined_ambiguous_partial_release": 0,
        "quarantined_out_of_range_scores": 0,
        "quarantined_out_of_range_components": 0,
        "quarantined_duplicate_round_student": 0,
        "backfilled_result_workspace_id": 0,
        "backfilled_row_status_entered": 0,
        "backfilled_row_status_not_started": 0,
        "mapped_draft_to_published_rounds": 0,
        "backfilled_snapshots": 0,
    }

    # 1. Backfill result_entries.workspace_id from review_rounds.workspace_id
    res_ws = conn.execute(
        text(
            """
            UPDATE result_entries
            SET workspace_id = (
                SELECT rr.workspace_id FROM review_rounds rr WHERE rr.id = result_entries.round_id
            )
            WHERE workspace_id IS NULL
            """
        )
    )
    stats["backfilled_result_workspace_id"] = max(0, res_ws.rowcount or 0)

    # 2. Backfill result_entries.row_status deterministically
    res_entered = conn.execute(
        text(
            "UPDATE result_entries SET row_status = 'entered' "
            "WHERE score IS NOT NULL AND (row_status IS NULL OR row_status = 'not_started')"
        )
    )
    stats["backfilled_row_status_entered"] = max(0, res_entered.rowcount or 0)

    res_ns = conn.execute(
        text(
            "UPDATE result_entries SET row_status = 'not_started' "
            "WHERE score IS NULL AND row_status IS NULL"
        )
    )
    stats["backfilled_row_status_not_started"] = max(0, res_ns.rowcount or 0)

    # 3. Quarantine duplicate (round_id, student_id) rows (report only; never silently delete)
    dup_rows = conn.execute(
        text(
            """
            SELECT round_id, student_id, COUNT(*) AS cnt
            FROM result_entries
            GROUP BY round_id, student_id
            HAVING COUNT(*) > 1
            """
        )
    ).fetchall()
    for rid, sid, cnt in dup_rows:
        if _insert_quarantine(
            conn,
            entity_type="result_entry_group",
            entity_id=f"{rid}:{sid}",
            workspace_id=None,
            round_id=rid,
            category="DUPLICATE_ROUND_STUDENT",
            details={"round_id": rid, "student_id": sid, "count": cnt},
            now_iso=now,
        ):
            stats["quarantined_duplicate_round_student"] += 1

    # 4. Quarantine result_entries missing workspace_memberships
    missing_wm_rows = conn.execute(
        text(
            """
            SELECT re.id, re.workspace_id, re.round_id, re.student_id, re.score, re.is_released, rr.result_status
            FROM result_entries re
            JOIN review_rounds rr ON rr.id = re.round_id
            LEFT JOIN workspace_memberships wm
              ON wm.workspace_id = re.workspace_id AND wm.user_id = re.student_id
            WHERE wm.id IS NULL
            ORDER BY re.id
            """
        )
    ).fetchall()
    for eid, ws_id, rid, sid, score, is_rel, r_status in missing_wm_rows:
        if _insert_quarantine(
            conn,
            entity_type="result_entry",
            entity_id=str(eid),
            workspace_id=ws_id,
            round_id=rid,
            category="MISSING_WORKSPACE_MEMBERSHIP",
            details={
                "result_entry_id": eid,
                "student_id": sid,
                "score": str(score) if score is not None else None,
                "is_released": bool(is_rel),
                "round_status": r_status,
            },
            now_iso=now,
        ):
            stats["quarantined_missing_ws_membership"] += 1

    # 5. Quarantine out-of-range result_entries and component_scores
    bad_scores = conn.execute(
        text(
            """
            SELECT re.id, re.workspace_id, re.round_id, re.score, rr.max_score
            FROM result_entries re
            JOIN review_rounds rr ON rr.id = re.round_id
            WHERE re.score IS NOT NULL AND (re.score < 0 OR re.score > rr.max_score)
            ORDER BY re.id
            """
        )
    ).fetchall()
    for eid, ws_id, rid, score, max_s in bad_scores:
        if _insert_quarantine(
            conn,
            entity_type="result_entry",
            entity_id=str(eid),
            workspace_id=ws_id,
            round_id=rid,
            category="SCORE_OUT_OF_RANGE",
            details={"score": str(score), "max_score": str(max_s)},
            now_iso=now,
        ):
            stats["quarantined_out_of_range_scores"] += 1

    bad_comps = conn.execute(
        text(
            """
            SELECT cs.id, re.workspace_id, re.round_id, cs.component_id, cs.score, ac.max_score
            FROM component_scores cs
            JOIN result_entries re ON re.id = cs.result_entry_id
            JOIN assessment_components ac ON ac.id = cs.component_id
            WHERE cs.score IS NOT NULL AND (cs.score < 0 OR cs.score > ac.max_score)
            ORDER BY cs.id
            """
        )
    ).fetchall()
    for csid, ws_id, rid, cid, score, max_s in bad_comps:
        if _insert_quarantine(
            conn,
            entity_type="component_score",
            entity_id=str(csid),
            workspace_id=ws_id,
            round_id=rid,
            category="COMPONENT_SCORE_OUT_OF_RANGE",
            details={"component_id": cid, "score": str(score), "max_score": str(max_s)},
            now_iso=now,
        ):
            stats["quarantined_out_of_range_components"] += 1

    # 6. Quarantine ambiguous partial-release rounds (mixed released & unreleased)
    ambiguous_rounds = conn.execute(
        text(
            """
            SELECT rr.id, rr.workspace_id, rr.result_status,
                   SUM(CASE WHEN re.is_released THEN 1 ELSE 0 END) AS rel_cnt,
                   SUM(CASE WHEN NOT re.is_released THEN 1 ELSE 0 END) AS unrel_cnt
            FROM review_rounds rr
            JOIN result_entries re ON re.round_id = rr.id
            GROUP BY rr.id, rr.workspace_id, rr.result_status
            HAVING SUM(CASE WHEN re.is_released THEN 1 ELSE 0 END) > 0
               AND SUM(CASE WHEN NOT re.is_released THEN 1 ELSE 0 END) > 0
            ORDER BY rr.id
            """
        )
    ).fetchall()
    ambiguous_ids = set()
    for rid, ws_id, r_status, rel_cnt, unrel_cnt in ambiguous_rounds:
        ambiguous_ids.add(rid)
        if _insert_quarantine(
            conn,
            entity_type="review_round",
            entity_id=str(rid),
            workspace_id=ws_id,
            round_id=rid,
            category="AMBIGUOUS_PARTIAL_RELEASE",
            details={
                "original_status": r_status,
                "released_count": int(rel_cnt),
                "unreleased_count": int(unrel_cnt),
                "action": "Preserved per-entry is_released flags; queued for manual reconciliation.",
            },
            now_iso=now,
        ):
            stats["quarantined_ambiguous_partial_release"] += 1

    # 7. Deterministically map DRAFT rounds where ALL entries are already released -> PUBLISHED
    draft_all_rel = conn.execute(
        text(
            """
            SELECT rr.id, rr.workspace_id
            FROM review_rounds rr
            WHERE rr.result_status = 'DRAFT'
              AND EXISTS (SELECT 1 FROM result_entries re WHERE re.round_id = rr.id)
              AND NOT EXISTS (SELECT 1 FROM result_entries re WHERE re.round_id = rr.id AND re.is_released = FALSE)
            ORDER BY rr.id
            """
        )
    ).fetchall()
    for rid, ws_id in draft_all_rel:
        if rid in ambiguous_ids:
            continue
        conn.execute(
            text("UPDATE review_rounds SET result_status = 'PUBLISHED', updated_at = :now WHERE id = :rid"),
            {"now": now, "rid": rid},
        )
        stats["mapped_draft_to_published_rounds"] += 1

    # 8. Backfill immutable publication snapshots for PUBLISHED/CORRECTED rounds missing one
    pub_rounds = conn.execute(
        text(
            """
            SELECT rr.id, rr.workspace_id, rr.max_score, rr.weight, rr.approved_by_id,
                   COALESCE(rr.approved_at, rr.updated_at, rr.created_at) AS pub_ts,
                   w.owner_id
            FROM review_rounds rr
            JOIN workspaces w ON w.id = rr.workspace_id
            LEFT JOIN result_publication_snapshots rps ON rps.round_id = rr.id
            WHERE rr.result_status IN ('PUBLISHED', 'CORRECTED')
              AND rps.id IS NULL
            ORDER BY rr.id
            """
        )
    ).fetchall()
    for rid, ws_id, max_score, weight, approved_by_id, pub_ts, owner_id in pub_rounds:
        entries = conn.execute(
            text(
                """
                SELECT id, student_id, score, row_status, is_released, released_at, feedback
                FROM result_entries
                WHERE round_id = :rid AND is_released = TRUE
                ORDER BY student_id ASC, id ASC
                """
            ),
            {"rid": rid},
        ).fetchall()
        payload_entries: List[Dict[str, Any]] = [
            {
                "result_entry_id": e[0],
                "student_id": e[1],
                "score": str(Decimal(str(e[2])).quantize(Decimal("0.01"))) if e[2] is not None else None,
                "row_status": e[3],
                "released_at": e[5].isoformat() if hasattr(e[5], "isoformat") else (str(e[5]) if e[5] else None),
                "feedback": e[6],
            }
            for e in entries
        ]
        payload = {
            "source": "stage4_legacy_backfill",
            "workspace_id": ws_id,
            "round_id": rid,
            "round_max_score": str(Decimal(str(max_score)).quantize(Decimal("0.01"))),
            "round_weight": str(Decimal(str(weight)).quantize(Decimal("0.01"))) if weight is not None else None,
            "entries": payload_entries,
        }
        canonical = _json_dumps(payload)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        publisher_id = approved_by_id or owner_id
        conn.execute(
            text(
                """
                INSERT INTO result_publication_snapshots
                (workspace_id, round_id, published_by_id, published_at, idempotency_key, entry_count, snapshot_payload, content_hash)
                VALUES (:ws_id, :rid, :pub_by, :pub_at, NULL, :cnt, :payload, :hash)
                """
            ),
            {
                "ws_id": ws_id,
                "rid": rid,
                "pub_by": publisher_id,
                "pub_at": pub_ts or now,
                "cnt": len(payload_entries),
                "payload": canonical,
                "hash": digest,
            },
        )
        stats["backfilled_snapshots"] += 1

    return stats
