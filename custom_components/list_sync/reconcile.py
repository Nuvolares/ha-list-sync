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


def merge_same_name(
    items: list[Item],
    skip: set[str] | frozenset[str] = frozenset(),
    details: dict[str, str] | None = None,
) -> list[Item]:
    """
    Turn a read-only list into one item per name.

    Recipe lists (Cookidoo) hold one line per recipe, so "garlic cloves" can be
    there three times. The merged item's uid is its name, so it stays the same
    when another recipe adds the same thing; its amounts are joined with " + ".
    It counts as done only when every line of that name is done. Names in
    `skip` (compared loosely) are left out, e.g. water. `details` can give a
    better description per name, e.g. the amount per recipe.
    """
    details = details or {}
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
                description=details.get(key) or " + ".join(amounts) or None,
            )
        )
    return merged


def finished_recipes(
    recipes: list[tuple[str, list[str]]],
    lines: dict[str, list[tuple[str, str]]],
    skip: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """
    Recipes on a recipe shopping list (Cookidoo) whose items are all ticked off.

    `recipes` is [(recipe id, [ingredient names])]; `lines` maps each merged
    uid ("name:<name>") to the real lines [(uid, status)]. A name shared with
    another recipe counts only when all its lines are done, so a recipe is
    never cleared while something it shares is still needed. Names in `skip`
    (water) and names no longer on the list do not count.
    """
    done = []
    for rid, names in recipes:
        keys = {norm(n) for n in names} - set(skip) - {""}
        statuses = [st for k in keys for _, st in lines.get(f"name:{k}", [])]
        if statuses and all(st == COMPLETED for st in statuses):
            done.append(rid)
    return done


def recipes_removed(
    before: list[tuple[str, list[str]]],
    after: list[tuple[str, list[str]]],
) -> set[str]:
    """
    Ingredient names (normalised) that left a recipe list with their recipe.

    `before` and `after` are [(recipe id, [ingredient names])] from two reads.
    A name still used by a recipe that stayed is not included: only items whose
    every recipe was taken off count as gone on purpose.
    """
    kept_ids = {rid for rid, _ in after}
    still = {norm(n) for _, names in after for n in names}
    gone = {norm(n) for rid, names in before if rid not in kept_ids for n in names}
    return gone - still - {""}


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
    labels: dict[str, str] | None = None,
    tick_back: set[str] | None = None,
    explained: dict[str, set[str]] | None = None,
) -> Plan:
    """
    Work out one sync pass.

    `modes` maps each list to MAIN/BOTH/PULL. `current` holds the items of the
    lists that could be read: a list missing from it is left alone this pass,
    so an unavailable list is never taken for an emptied one. `trusted` lists
    may lose many items at once (the mass-gone check already saw it repeat).
    `explained` holds, per list, item names known to have left on purpose (a
    recipe taken off Cookidoo's list took its ingredients with it): those do not
    count towards the mass-gone check, so they leave the other lists right away.
    `labels` names each list for people ("Alexa", "Cookidoo"): items that came
    from another list say so in their description on the main list.
    """
    trusted = trusted or set()
    explained = explained or {}
    labels = labels or {}
    # read-only lists that still get ticked off (and reopened) when the main list does
    tick_back = {e for e in (tick_back or set()) if modes.get(e) == PULL}
    records = [_copy(r) for r in records]
    by_uid = {e: {i.uid: i for i in items} for e, items in current.items()}
    order = _priority(modes)
    writable = [e for e in order if modes[e] in (MAIN, BOTH)]
    ops: list[Op] = []

    # Lists that suddenly lost most of their linked items are skipped as suspect.
    suspect: list[str] = []
    for e in current:
        linked = [r for r in records if e in r["uids"]]
        # Only open items count: ticked-off items being cleared away is normal tidying.
        gone = [
            r
            for r in linked
            if r["uids"][e] not in by_uid[e]
            and (r["seen"].get(e) or [None, None])[1] != COMPLETED
            and norm(r["summary"]) not in explained.get(e, ())
        ]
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
            r["description"] = None  # its amount and recipe no longer apply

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

        # Ticked off (or reopened) elsewhere: also on read-only lists that allow it. Only the status.
        for e in tick_back:
            if e in present and present[e].status != status:
                ops.append(Op("update", e, record=r["id"], uid=present[e].uid, status=status))

        # The amount comes from the read-only list that has the item (step 5 writes it).
        pull_here = next((e for e in present if modes.get(e) == PULL), None)
        if pull_here and present[pull_here].description != r.get("description"):
            main_item = next((i for e, i in present.items() if modes.get(e) == MAIN), None)
            if main_item is not None and main_item.description == r.get("description"):
                r["note"] = main_item.description  # it shows what we wrote: ours to replace
            r["description"] = present[pull_here].description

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
                if modes[e] == PULL and not match.get("tomb"):
                    match["description"] = item.description
                continue
            r = {
                "id": uuid.uuid4().hex,
                "summary": item.summary,
                "status": NEEDS_ACTION,
                "origin": e,
                "from": labels.get(e),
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
            note = _note(r, modes, labels) if modes[e] == MAIN else None  # Alexa etc.: name only
            ops.append(Op("add", e, record=r["id"], summary=r["summary"], status=NEEDS_ACTION, description=note))
            if note:
                r["note"] = note
            r.setdefault("pending", {})[e] = now

    # 5. The note on the main list's item: the recipe and amount from a read-only list.
    main = next((e for e in modes if modes[e] == MAIN), None)
    for r in records:
        if r.get("tomb") or main not in by_uid or main not in r["uids"]:
            continue
        item = by_uid[main].get(r["uids"][main])
        if item is None:
            continue
        note = _note(r, modes, labels)
        if (item.description or None) == note:
            r["note"] = note
            continue
        # Only replace a note we wrote, never your own.
        if item.description not in (None, r.get("note")):
            continue
        if note or item.description:
            ops.append(Op("update", main, record=r["id"], uid=item.uid, description=note or ""))
        r["note"] = note

    return Plan(ops=ops, records=records, suspect=suspect)


def _note(r: dict[str, Any], modes: dict[str, str], labels: dict[str, str]) -> str | None:
    """
    The note on the main list's item: what a read-only list says about it,
    e.g. '1/4 gal for [Soup](link)' or '80 g'. None when no read-only list has it.
    """
    if any(modes.get(e) == PULL for e in r["uids"]):
        return r.get("description") or None
    return None


def _copy(r: dict[str, Any]) -> dict[str, Any]:
    return {
        **r,
        "uids": dict(r.get("uids", {})),
        "seen": {k: list(v) for k, v in r.get("seen", {}).items()},
        "pending": dict(r.get("pending", {})),
    }
