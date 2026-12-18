"""Tests for the pure sync logic."""

from __future__ import annotations

from reconcile import (
    BOTH,
    COMPLETED,
    MAIN,
    NEEDS_ACTION,
    PULL,
    Item,
    merge_same_name,
    plan,
)

M, A, C = "todo.main", "todo.alexa", "todo.cookidoo"
MODES = {M: MAIN, A: BOTH, C: PULL}


def run(current, records=None, now=1000.0, modes=MODES):
    return plan(modes, current, records or [], now)


def settle(current, records, now=1000.0):
    """Apply a plan's adds as if the lists accepted them, then sync again."""
    p = run(current, records, now)
    cur = {k: list(v) for k, v in current.items()}
    for n, op in enumerate(p.ops):
        if op.kind == "add":
            cur[op.entity].append(Item(f"{op.entity}-new{n}", op.summary, op.status))
    return run(cur, p.records, now + 1), cur


def test_new_alexa_item_goes_to_main():
    p = run({M: [], A: [Item("a1", "Milk")], C: []})
    adds = [o for o in p.ops if o.kind == "add"]
    assert [(o.entity, o.summary) for o in adds] == [(M, "Milk")]


def test_new_main_item_goes_to_alexa_not_cookidoo():
    p = run({M: [Item("m1", "Eggs")], A: [], C: []})
    assert [(o.kind, o.entity) for o in p.ops] == [("add", A)]


def test_add_is_bound_and_not_repeated():
    p2, _ = settle({M: [Item("m1", "Eggs")], A: [], C: []}, [])
    assert p2.ops == []
    rec = p2.records[0]
    assert set(rec["uids"]) == {M, A}
    assert rec["pending"] == {}


def test_same_name_on_both_links_without_adding():
    p = run({M: [Item("m1", "Bread")], A: [Item("a1", "bread ")], C: []})
    assert p.ops == []
    assert p.records[0]["uids"] == {M: "m1", A: "a1"}


def test_check_off_on_alexa_reaches_main():
    p = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bread")], C: []})
    p2 = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bread", COMPLETED)], C: []}, p.records)
    assert [(o.kind, o.entity, o.status) for o in p2.ops] == [("update", M, COMPLETED)]


def test_delete_on_main_removes_from_alexa():
    p = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bread")], C: []})
    p2 = run({M: [], A: [Item("a1", "Bread")], C: []}, p.records)
    assert [(o.kind, o.entity, o.uids) for o in p2.ops] == [("remove", A, ["a1"])]
    assert p2.records == []


def test_rename_on_main_reaches_alexa():
    p = run({M: [Item("m1", "Bred")], A: [Item("a1", "Bred")], C: []})
    p2 = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bred")], C: []}, p.records)
    ops = [(o.kind, o.entity, o.summary) for o in p2.ops]
    assert ops == [("update", A, "Bread")]


def test_cookidoo_item_flows_in_and_is_never_written():
    p, cur = settle({M: [], A: [], C: [Item("c1", "Flour", description="500 g")]}, [])
    assert all(o.entity != C for o in p.ops)
    assert {M, A, C} <= set(p.records[0]["uids"])


def test_cookidoo_description_goes_to_main_add():
    p = run({M: [], A: [], C: [Item("c1", "Flour", description="500 g")]})
    main_add = next(o for o in p.ops if o.entity == M)
    alexa_add = next(o for o in p.ops if o.entity == A)
    assert main_add.description == "500 g"
    assert alexa_add.description is None


def test_deleted_cookidoo_item_does_not_come_back():
    p, cur = settle({M: [], A: [], C: [Item("c1", "Flour")]}, [])
    rec = p.records[0]
    cur[M] = [i for i in cur[M] if i.uid != rec["uids"][M]]
    p2 = run(cur, p.records, 2000)
    assert [o.entity for o in p2.ops if o.kind == "remove"] == [A]
    assert p2.records[0]["tomb"]
    cur[A] = []
    p3 = run(cur, p2.records, 3000)
    assert p3.ops == []


def test_cookidoo_dropping_its_item_removes_it():
    p, cur = settle({M: [], A: [], C: [Item("c1", "Flour")]}, [])
    cur[C] = []
    p2 = run(cur, p.records, 2000)
    assert sorted(o.entity for o in p2.ops if o.kind == "remove") == [A, M]


def test_unreadable_list_is_left_alone():
    p = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bread")], C: []})
    p2 = run({M: [Item("m1", "Bread")], C: []}, p.records)
    assert p2.ops == []
    assert p2.records[0]["uids"][A] == "a1"


def test_list_that_suddenly_empties_is_suspect():
    names = ["A", "B", "C", "D", "E"]
    cur = {M: [Item(f"m{n}", n) for n in names], A: [Item(f"a{n}", n) for n in names], C: []}
    p = run(cur)
    p2 = run({M: cur[M], A: [], C: []}, p.records)
    assert p2.suspect == [A]
    assert p2.ops == []


def test_completed_items_are_not_imported():
    p = run({M: [], A: [Item("a1", "Old", COMPLETED)], C: []})
    assert p.ops == [] and p.records == []


def test_pending_add_is_retried_after_timeout():
    p = run({M: [Item("m1", "Eggs")], A: [], C: []}, now=0)
    p2 = run({M: [Item("m1", "Eggs")], A: [], C: []}, p.records, now=100)
    assert p2.ops == []
    p3 = run({M: [Item("m1", "Eggs")], A: [], C: []}, p2.records, now=1000)
    assert [(o.kind, o.entity) for o in p3.ops] == [("add", A)]


def test_failed_write_is_retried():
    p = run({M: [Item("m1", "Bread")], A: [Item("a1", "Bread")], C: []})
    p2 = run({M: [Item("m1", "Bread", COMPLETED)], A: [Item("a1", "Bread")], C: []}, p.records)
    assert [o.entity for o in p2.ops] == [A]
    # The write to Alexa did not happen; next pass must try again, not revert main.
    p3 = run({M: [Item("m1", "Bread", COMPLETED)], A: [Item("a1", "Bread")], C: []}, p2.records)
    assert [(o.entity, o.status) for o in p3.ops] == [(A, COMPLETED)]
    assert NEEDS_ACTION not in [o.status for o in p3.ops]


def test_merge_same_name_joins_amounts_and_skips():
    items = [
        Item("1", "garlic cloves", description="3"),
        Item("2", "Garlic cloves ", description="0.5 - 1 oz"),
        Item("3", "water", description="150 g"),
        Item("4", "onions", COMPLETED, "100 g"),
        Item("5", "onions", NEEDS_ACTION, "150 g"),
    ]
    merged = {i.uid: i for i in merge_same_name(items, {"water"})}
    assert set(merged) == {"name:garlic cloves", "name:onions"}
    assert merged["name:garlic cloves"].description == "3 + 0.5 - 1 oz"
    assert merged["name:onions"].status == NEEDS_ACTION


def test_cookidoo_amount_change_updates_main_only():
    p, cur = settle({M: [], A: [], C: merge_same_name([Item("c1", "Garlic", description="3")])}, [])
    cur[C] = merge_same_name([Item("c1", "Garlic", description="3"), Item("c9", "garlic", description="2")])
    p2 = run(cur, p.records, 2000)
    assert [(o.entity, o.description) for o in p2.ops] == [(M, "3 + 2")]
    p3 = run(cur, p2.records, 3000)
    assert p3.ops == []
