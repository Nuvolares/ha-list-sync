"""
The sync logic, free of Home Assistant: given every list's items and what was
seen last time, work out what changed and what to write where.

A group has one MAIN list (the Home Assistant list everything lives in), any
number of BOTH lists (kept in step both ways, e.g. Alexa) and any number of
PULL lists (read only, e.g. Cookidoo: their items flow in, nothing is written).

Each item that exists on several lists is one RECORD: its uid on every list,
the summary and status it should have, and per list what was last seen there.
A list changed an item when what it shows now differs from what was last seen
there; that change then goes to every writable list. Comparing per list (not
against the record) means a write that failed is retried instead of being
mistaken for a change on that list.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

MAIN, BOTH, PULL = "main", "both", "pull"
NEEDS_ACTION, COMPLETED = "needs_action", "completed"

# An item added to a list but not seen there yet is re-added after this long.
PENDING_RETRY_S = 600
# More than this share of a list's linked items vanishing at once is suspect
# (a list that came back empty after an outage), unless it keeps happening.
MASS_GONE_SHARE = 0.5
MASS_GONE_MIN = 4


@dataclass(frozen=True)
class Item:
    """One item as a to-do list reports it."""

    uid: str
    summary: str
    status: str = NEEDS_ACTION
    description: str | None = None

    @classmethod
    def from_service(cls, raw: dict[str, Any]) -> Item:
        """Read an item from todo.get_items."""
        return cls(
            uid=str(raw.get("uid")),
            summary=str(raw.get("summary") or ""),
            status=raw.get("status") or NEEDS_ACTION,
            description=raw.get("description") or None,
        )


@dataclass
class Op:
    """One write to a list."""

    kind: str  # "add" | "update" | "remove"
    entity: str
    record: str | None = None
    summary: str | None = None
    status: str | None = None
    description: str | None = None
    uid: str | None = None
    uids: list[str] = field(default_factory=list)
    rename: bool = False
    prev_seen: list[str] | None = None


@dataclass
class Plan:
    """The writes to make, the records to keep, and the lists skipped as suspect."""

    ops: list[Op]
    records: list[dict[str, Any]]
    suspect: list[str]


def norm(text: str) -> str:
    """Compare names loosely: case, spacing and a trailing full stop do not count."""
    return re.sub(r"\s+", " ", (text or "").strip().rstrip(".")).casefold()


def merge_same_name(items: list[Item], skip: set[str] | frozenset[str] = frozenset()) -> list[Item]:
    """
    Turn a read-only list into one item per name.

    Recipe lists (Cookidoo) hold one line per recipe, so "garlic cloves" can be
    there three times. The merged item's uid is its name, so it stays the same
    when another recipe adds the same thing; its amounts are joined with " + ".
    It counts as done only when every line of that name is done. Names in
    `skip` (compared loosely) are left out, e.g. water.
    """
    groups: dict[str, list[Item]] = {}
    for item in items:
        key = norm(item.summary)
        if key and key not in skip:
            groups.setdefault(key, []).append(item)
    merged = []
    for key, group in groups.items():
        amounts = [i.description for i in group if i.description]
        merged.append(
            Item(
                uid=f"name:{key}",
                summary=group[0].summary,
                status=COMPLETED if all(i.status == COMPLETED for i in group) else NEEDS_ACTION,
                description=" + ".join(amounts) or None,
            )
        )
    return merged


def _priority(modes: dict[str, str]) -> list[str]:
    order = {MAIN: 0, BOTH: 1, PULL: 2}
    return sorted(modes, key=lambda e: (order[modes[e]], list(modes).index(e)))


def plan(
    modes: dict[str, str],
    current: dict[str, list[Item]],
    records: list[dict[str, Any]],
    now: float,
    *,
    trusted: set[str] | None = None,
) -> Plan:
    """
    Work out one sync pass.

    `modes` maps each list to MAIN/BOTH/PULL. `current` holds the items of the
    lists that could be read: a list missing from it is left alone this pass,
    so an unavailable list is never taken for an emptied one. `trusted` lists
    may lose many items at once (the mass-gone check already saw it repeat).
    """
    trusted = trusted or set()
    records = [_copy(r) for r in records]
    by_uid = {e: {i.uid: i for i in items} for e, items in current.items()}
    order = _priority(modes)
    writable = [e for e in order if modes[e] in (MAIN, BOTH)]
    ops: list[Op] = []

    # Lists that suddenly lost most of their linked items are skipped as suspect.
    suspect: list[str] = []
    for e in current:
        linked = [r for r in records if e in r["uids"]]
        gone = [r for r in linked if r["uids"][e] not in by_uid[e]]
        if (
            e not in trusted
            and len(gone) >= MASS_GONE_MIN
            and len(gone) > MASS_GONE_SHARE * len(linked)
        ):
            suspect.append(e)
    for e in suspect:
        current = {k: v for k, v in current.items() if k != e}
        by_uid.pop(e, None)
    seen_now = set(current)

    claimed: dict[str, set[str]] = {e: set() for e in current}
    for r in records:
        for e, uid in r["uids"].items():
            if e in claimed:
                claimed[e].add(uid)

    def unclaimed(e: str) -> list[Item]:
        return [i for i in current.get(e, []) if i.uid not in claimed[e]]

    # 1. Items we added earlier: find them by name once the list shows them.
    for r in records:
        for e, since in list(r.get("pending", {}).items()):
            if e not in seen_now:
                continue
            match = next(
                (i for i in unclaimed(e) if norm(i.summary) == norm(r["summary"])),
                None,
            )
            if match:
                r["uids"][e] = match.uid
                r["seen"][e] = [match.summary, match.status]
                claimed[e].add(match.uid)
                del r["pending"][e]
            elif now - since > PENDING_RETRY_S:
                del r["pending"][e]  # never showed up: step 4 adds it again

    # 2. Linked items: deletions, then changes.
    kept: list[dict[str, Any]] = []
    for r in records:
        present = {
            e: by_uid[e][uid]
            for e, uid in r["uids"].items()
            if e in seen_now and uid in by_uid[e]
        }
        gone = [e for e, uid in r["uids"].items() if e in seen_now and uid not in by_uid[e]]

        if r.get("tomb"):
            # Deleted in Home Assistant; remembered so a pull list does not bring it back.
            if all(e in gone or e not in modes for e in r["uids"]):
                continue
            for e in gone:
                del r["uids"][e]
            kept.append(r)
            continue

        deleted_by = [e for e in gone if modes.get(e) in (MAIN, BOTH)]
        deleted_by += [e for e in gone if modes.get(e) == PULL and r.get("origin") == e]
        if deleted_by:
            for e, item in present.items():
                if modes.get(e) in (MAIN, BOTH):
                    ops.append(Op("remove", e, record=r["id"], uids=[item.uid]))
            pull_left = {e: uid for e, uid in r["uids"].items() if modes.get(e) == PULL and e in present}
            if pull_left:
                kept.append({**r, "uids": pull_left, "tomb": True, "pending": {}, "seen": {}})
            continue
        for e in gone:  # a pull list dropped an item it did not bring: just unlink
            del r["uids"][e]
            r["seen"].pop(e, None)

        summary, status = r["summary"], r["status"]
        for e in order:
            if e not in present:
                continue
            last = r["seen"].get(e)
            item = present[e]
            if last is None or item.summary != last[0]:
                if last is not None and norm(item.summary) != norm(summary):
                    summary = item.summary
                    break
        for e in order:
            if e not in present:
                continue
            last = r["seen"].get(e)
            item = present[e]
            if last is not None and item.status != last[1] and item.status != status:
                status = item.status
                break
        r["summary"], r["status"] = summary, status

        # A read-only list that brought the item changed its amount: update the main list.
        origin = r.get("origin")
        if modes.get(origin) == PULL and origin in present:
            desc = present[origin].description
            if desc != r.get("description"):
                r["description"] = desc
                main = next((m for m in present if modes.get(m) == MAIN), None)
                if main and desc:
                    ops.append(Op("update", main, record=r["id"], uid=present[main].uid, description=desc))

        for e, item in present.items():
            if modes.get(e) in (MAIN, BOTH) and (
                norm(item.summary) != norm(summary) or item.status != status
            ):
                ops.append(
                    Op(
                        "update",
                        e,
                        record=r["id"],
                        uid=item.uid,
                        summary=summary,
                        status=status,
                        rename=norm(item.summary) != norm(summary),
                        prev_seen=r["seen"].get(e),
                    )
                )
            # Record what the list really shows: a write that fails then differs
            # from the record and is retried, and is not read as a change there.
            r["seen"][e] = [item.summary, item.status]
        kept.append(r)
    records = kept

    # 3. New items: link to an open item of the same name, or add everywhere.
    for e in order:
        if e not in seen_now:
            continue
        for item in unclaimed(e):
            if item.status != NEEDS_ACTION:
                continue  # old ticked-off items are not imported
            if item.uid in claimed[e]:
                continue
            match = next(
                (
                    r
                    for r in records
                    if not r.get("tomb")
                    and e not in r["uids"]
                    and e not in r.get("pending", {})
                    and r["status"] == NEEDS_ACTION
                    and norm(r["summary"]) == norm(item.summary)
                ),
                None,
            )
            if match is None and modes[e] == PULL:
                match = next(
                    (
                        r
                        for r in records
                        if r.get("tomb") and e not in r["uids"] and norm(r["summary"]) == norm(item.summary)
                    ),
                    None,
                )
            if match is not None:
                match["uids"][e] = item.uid
                match["seen"][e] = [item.summary, item.status]
                claimed[e].add(item.uid)
                if modes[e] == PULL and item.description and not match.get("tomb"):
                    main = next((m for m in writable if modes[m] == MAIN and m in match["uids"]), None)
                    if main and not match.get("description"):
                        match["description"] = item.description
                        ops.append(
                            Op("update", main, record=match["id"], uid=match["uids"][main], description=item.description)
                        )
                continue
            r = {
                "id": uuid.uuid4().hex,
                "summary": item.summary,
                "status": NEEDS_ACTION,
                "origin": e,
                "description": item.description,
                "uids": {e: item.uid},
                "seen": {e: [item.summary, item.status]},
                "pending": {},
            }
            claimed[e].add(item.uid)
            records.append(r)

    # 4. Open records missing on a writable list: link a same-named item there, or add it.
    for r in records:
        if r.get("tomb") or r["status"] != NEEDS_ACTION:
            continue
        for e in writable:
            if e not in seen_now or e in r["uids"] or e in r.get("pending", {}):
                continue
            twin = next(
                (i for i in unclaimed(e) if i.status == NEEDS_ACTION and norm(i.summary) == norm(r["summary"])),
                None,
            )
            if twin:
                r["uids"][e] = twin.uid
                r["seen"][e] = [twin.summary, twin.status]
                claimed[e].add(twin.uid)
                continue
            ops.append(
                Op(
                    "add",
                    e,
                    record=r["id"],
                    summary=r["summary"],
                    status=NEEDS_ACTION,
                    description=r.get("description") if modes[e] == MAIN else None,
                )
            )
            r.setdefault("pending", {})[e] = now

    return Plan(ops=ops, records=records, suspect=suspect)


def _copy(r: dict[str, Any]) -> dict[str, Any]:
    return {
        **r,
        "uids": dict(r.get("uids", {})),
        "seen": {k: list(v) for k, v in r.get("seen", {}).items()},
        "pending": dict(r.get("pending", {})),
    }
