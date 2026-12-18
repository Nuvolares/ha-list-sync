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
- A list that suddenly loses most of its items is left alone for three passes before it is believed.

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
