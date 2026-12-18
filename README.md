# List Sync

Keep one Home Assistant to-do list as the main list, and keep other lists in step with it.

Voice assistants come and go; your lists should not. Make a list in Home Assistant (Local To-do)
the one everything lives in, and let List Sync keep the assistant's list (Alexa, Google, Microsoft)
the same, both ways. Lists you only want to read from, such as the Cookidoo shopping list, send
their items in and are never written to.

## What gets synced

| Change | Main list → two-way lists | Two-way list → main (and the other two-way lists) | Read-only list → main |
| --- | --- | --- | --- |
| New item | added | added | added (with its quantity as the description) |
| Ticked off / reopened | yes | yes | — |
| Renamed | yes | yes | — |
| Deleted | yes | yes | when the read-only list drops an item it brought in |

- Items with the same name (case and spacing ignored) are linked instead of added twice.
- A read-only list's lines with the same name become one item, amounts joined ("garlic cloves — 3 + 0.5 - 1 oz"). Names in **Leave out of read-only lists** (default: water) are skipped.
- An item from a read-only list that you delete in Home Assistant does not come back.
- Old ticked-off items are not imported.
- A list that cannot be read (offline, logged out) is left alone, never taken for an empty list.
- A list that suddenly loses most of its open items is left alone for three passes before it is believed (ticked-off items being cleared away is normal).

## Ticking off on a read-only list

Read-only lists can still get your check-offs: pick them under **Read-only lists that also get
ticked off**. When you tick an item off on the main list (or reopen it), the same item is ticked off
(or reopened) there, every line of it if several recipes need it. Nothing else is written to it: no
new items, names or deletions. Leave the setting empty to keep a list strictly read-only.

Cookidoo keeps a recipe on its shopping list even after everything for it was bought. On a Cookidoo
shopping list picked here, a recipe whose items are all ticked off (water and other skipped items
don't count) is taken off Cookidoo's shopping list, and its ticked-off items leave the main list.
An item shared with a recipe that is still open keeps both recipes on the list until it is done too.

## Recipe notes (Cookidoo)

When a Cookidoo recipe needs an item, its note on the main list says how much of it is for which recipe:

> **Milk**
> 1/4 gal for [Creamy tomato soup](https://cookidoo.international/recipes/recipe/…)

Two recipes needing the same item: `3 for Pasta with peppers + 2 for Chicken tikka masala`. The note
is added to items that were on the list already too, and goes away when the recipe is taken off the
Cookidoo shopping list (the item stays). A note you write yourself is never replaced.

The recipe names come from the Cookidoo integration's own login and are only read. Without them
(another read-only list, or Cookidoo not reachable) the note is just the amount.

## Seeing what is connected

Settings → Devices & services → List Sync → a group's device shows one sensor per connected list:

| Sensor | State | Says |
| --- | --- | --- |
| Home Assistant | Main list | Holds every item. |
| Alexa | Synced both ways | Gets every change from the main list and sends its own changes back. |
| Cookidoo: Shopping list | Read only | Its items are copied in; nothing is ever written to it. |

Each also shows whether the list can be read right now and how many items it has. **Last sync**
shows when the group last synced, how many changes it made, and any problem.

## Setup

Settings → Devices & services → Add integration → **List Sync**. Add one group per list:

- **Name**: for example *Shopping*.
- **Main list**: the Home Assistant list that holds everything.
- **Lists synced both ways**: for example the Alexa shopping list.
- **Lists only read from**: for example the Cookidoo shopping list.
- **Check every**: a fallback timer. Changes are also picked up a few seconds after any list changes.

To switch assistants, open the group's **Configure** and replace its list. The main list stays.

Each group gets a **Last sync** sensor (attributes: errors, linked and open items, unreadable or
suspect lists) and a **Sync now** button.

## How it works

Every pass reads all lists of a group with `todo.get_items`, compares each list with what it showed
last time, and writes the differences with `todo.add_item`, `todo.update_item` and
`todo.remove_item`. Links between items are kept in `.storage/list_sync.<entry id>`. Removing a
group forgets the links and leaves every list as it is.
