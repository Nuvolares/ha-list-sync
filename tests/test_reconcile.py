"""Tests for the pure sync logic."""

from __future__ import annotations

from reconcile import (
    BOTH,
    COMPLETED,
    MAIN,
    NEEDS_ACTION,
    PULL,
    Item,
    finished_recipes,
    merge_same_name,
    plan,
    recipes_removed,
)

M, A, C = "todo.main", "todo.alexa", "todo.cookidoo"
MODES = {M: MAIN, A: BOTH, C: PULL}


LABELS = {M: "Home Assistant", A: "Alexa", C: "Cookidoo"}


def run(current, records=None, now=1000.0, modes=MODES, labels=None):
    return plan(modes, current, records or [], now, labels=labels)


def apply(cur, p):
    """Make a plan's writes on the fake lists, like the real lists would."""
    for n, op in enumerate(p.ops):
        items = cur[op.entity]
        if op.kind == "add":
            items.append(Item(f"{op.entity}-{op.record}-{n}", op.summary, op.status, op.description))
        elif op.kind == "remove":
            cur[op.entity] = [i for i in items if i.uid not in op.uids]
        else:
            cur[op.entity] = [
                Item(
                    i.uid,
                    op.summary if op.rename and op.summary else i.summary,
                    op.status or i.status,
                    op.description if op.description is not None else i.description,
                )
                if i.uid == op.uid
                else i
                for i in items
            ]
    return p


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
    p = run({M: [], A: [], C: [Item("c1", "Flour", description="500 g")]}, labels=LABELS)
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
    cur = {M: [], A: [], C: merge_same_name([Item("c1", "Garlic", description="3")])}
    p = apply(cur, run(cur, labels=LABELS))
    p = apply(cur, run(cur, p.records, 1001, labels=LABELS))
    cur[C] = merge_same_name([Item("c1", "Garlic", description="3"), Item("c9", "garlic", description="2")])
    p2 = run(cur, p.records, 2000, labels=LABELS)
    assert [(o.entity, o.description) for o in p2.ops] == [(M, "3 + 2")]
    apply(cur, p2)
    assert run(cur, p2.records, 3000, labels=LABELS).ops == []


def test_recipe_for_item_already_on_the_list():
    """Milk was on the list already; a recipe then needs some: the note says how much, for which recipe."""
    cur = {M: [], A: [Item("a1", "Milk")], C: []}
    p = apply(cur, run(cur, labels=LABELS))
    p = apply(cur, run(cur, p.records, 1001, labels=LABELS))
    milk = next(i for i in cur[M] if i.summary == "Milk")
    assert milk.description is None
    details = {"milk": "1/4 gal for [Soup](https://x/soup)"}
    cur[C] = merge_same_name([Item("c1", "milk", description="0.25 gal")], details=details)
    p = apply(cur, run(cur, p.records, 2000, labels=LABELS))
    milk = next(i for i in cur[M] if i.summary == "Milk")
    assert milk.description == "1/4 gal for [Soup](https://x/soup)"
    assert len([i for i in cur[M] if i.summary.lower() == "milk"]) == 1
    # recipe removed in Cookidoo: milk stays, the recipe note goes
    cur[C] = []
    p = apply(cur, run(cur, p.records, 3000, labels=LABELS))
    milk = next(i for i in cur[M] if i.summary == "Milk")
    assert not milk.description


def test_own_note_is_never_replaced():
    cur = {M: [], A: [Item("a1", "Eggs")], C: []}
    p = apply(cur, run(cur, labels=LABELS))
    cur[M] = [Item(i.uid, i.summary, i.status, "the brown ones") for i in cur[M]]
    p2 = run(cur, p.records, 1001, labels=LABELS)
    assert p2.ops == []


def test_old_bare_amount_is_upgraded_to_recipe_note():
    cur = {M: [], A: [], C: merge_same_name([Item("c1", "Flour", description="500 g")])}
    p = apply(cur, run(cur, labels=LABELS))
    p = apply(cur, run(cur, p.records, 1001, labels=LABELS))
    # what 0.1.0 left behind: the bare amount as the note, and no memory of writing it
    cur[M] = [Item(i.uid, i.summary, i.status, "500 g") for i in cur[M]]
    for r in p.records:
        r.pop("note", None)
    cur[C] = merge_same_name([Item("c1", "Flour", description="500 g")], details={"flour": "500 g for Bread"})
    apply(cur, run(cur, p.records, 2000, labels=LABELS))
    assert next(i for i in cur[M]).description == "500 g for Bread"


def test_tick_off_reaches_a_tick_back_list_only():
    cur = {M: [], A: [], C: [Item("name:flour", "Flour")]}
    p = apply(cur, run(cur))
    p = apply(cur, run(cur, p.records, 1001))
    cur[M] = [Item(i.uid, i.summary, COMPLETED, i.description) for i in cur[M]]
    # strictly read-only: Cookidoo is not touched
    plain = run(cur, p.records, 2000)
    assert all(o.entity != C for o in plain.ops)
    # with tick-back: only the status goes to Cookidoo
    p2 = plan(MODES, cur, p.records, 2000, tick_back={C})
    tick = [o for o in p2.ops if o.entity == C]
    assert [(o.kind, o.uid, o.status, o.rename) for o in tick] == [("update", "name:flour", COMPLETED, False)]
    # once Cookidoo shows it ticked, nothing more is written
    cur[C] = [Item("name:flour", "Flour", COMPLETED)]
    apply(cur, p2)
    assert [o for o in plan(MODES, cur, p2.records, 3000, tick_back={C}).ops if o.entity == C] == []


def test_reopen_reaches_a_tick_back_list():
    cur = {M: [], A: [], C: [Item("name:flour", "Flour")]}
    p = apply(cur, plan(MODES, cur, [], 1000, tick_back={C}))
    p = apply(cur, plan(MODES, cur, p.records, 1001, tick_back={C}))
    cur[M] = [Item(i.uid, i.summary, COMPLETED, i.description) for i in cur[M]]
    p = plan(MODES, cur, p.records, 2000, tick_back={C})
    apply(cur, p)
    cur[C] = [Item("name:flour", "Flour", COMPLETED)]
    p = plan(MODES, cur, p.records, 2001, tick_back={C})
    cur[M] = [Item(i.uid, i.summary, NEEDS_ACTION, i.description) for i in cur[M]]
    p = plan(MODES, cur, p.records, 3000, tick_back={C})
    assert [(o.entity, o.status) for o in p.ops if o.entity == C] == [(C, NEEDS_ACTION)]


def test_finished_recipes_all_done_skips_water():
    lines = {
        "name:onions": [("a", "completed")],
        "name:water": [("b", "needs_action")],
        "name:garlic cloves": [("c", "completed"), ("d", "completed")],
    }
    assert finished_recipes([("r1", ["Onions", "water", "garlic cloves"])], lines, {"water"}) == ["r1"]


def test_finished_recipes_waits_for_shared_open_line():
    lines = {"name:onions": [("a", "completed")], "name:garlic cloves": [("c", "completed"), ("d", "needs_action")]}
    recipes = [("r1", ["onions", "garlic cloves"]), ("r2", ["garlic cloves"])]
    assert finished_recipes(recipes, lines) == []


def test_finished_recipes_needs_something_on_the_list():
    assert finished_recipes([("r1", ["onions"])], {}) == []
    assert finished_recipes([("r1", ["onions"])], {"name:onions": [("a", "needs_action")]}) == []


def test_clearing_done_items_is_not_suspect():
    modes = {M: MAIN, C: PULL}

    def items(status, prefix):
        return [Item(uid=f"{prefix}{i}", summary=f"x{i}", status=status) for i in range(6)]

    p1 = plan(modes, {M: [], C: items(NEEDS_ACTION, "name:x")}, [], 0.0)
    p2 = plan(modes, {M: items(NEEDS_ACTION, "m"), C: items(NEEDS_ACTION, "name:x")}, p1.records, 1.0)
    p3 = plan(modes, {M: items(COMPLETED, "m"), C: items(COMPLETED, "name:x")}, p2.records, 2.0)
    gone_open = plan(modes, {M: items(COMPLETED, "m"), C: []}, p2.records, 3.0)
    gone_done = plan(modes, {M: items(COMPLETED, "m"), C: []}, p3.records, 3.0)
    assert gone_open.suspect == [C]  # open items vanishing is still suspicious
    assert gone_done.suspect == []  # done items cleared away is normal


def test_recipes_removed_keeps_names_still_needed():
    before = [("r1", ["Onion", "Garlic", "Pasta"]), ("r2", ["Onion", "Rice"])]
    after = [("r2", ["Onion", "Rice"])]
    assert recipes_removed(before, after) == {"garlic", "pasta"}
    assert recipes_removed(before, before) == set()


def test_recipe_taken_off_cookidoo_leaves_main_list_at_once():
    """A removed meal empties Cookidoo's list: its ingredients go now, not after the suspect wait."""
    modes = {M: MAIN, C: PULL}
    names = ["Onion", "Garlic", "Pasta", "Tomatoes", "Basil"]
    ck = [Item(f"name:{n.lower()}", n) for n in names]
    p1 = plan(modes, {M: [], C: ck}, [], 0.0)
    cur = {M: [], C: ck}
    apply(cur, p1)
    p2 = plan(modes, cur, p1.records, 1.0)
    assert len(cur[M]) == 5
    # recipe removed in Cookidoo: list empty, but explained
    gone = plan(modes, {M: cur[M], C: []}, p2.records, 2.0, explained={C: {n.lower() for n in names}})
    assert gone.suspect == []
    assert sorted(o.kind for o in gone.ops) == ["remove"] * 5
    assert all(o.entity == M for o in gone.ops)
    # the same loss without an explanation is still held back as suspect
    unexplained = plan(modes, {M: cur[M], C: []}, p2.records, 2.0)
    assert unexplained.suspect == [C] and unexplained.ops == []
