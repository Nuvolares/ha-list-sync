# Changelog

## 0.3.0

- **Tick off on read-only lists (optional):** pick read-only lists under *Read-only lists that also get ticked off* (Configure). Ticking an item off on the main list, or reopening it, does the same there (every line of it, e.g. one per recipe). Nothing else is written to them.

## 0.2.1

- Connected-list sensors get a readable name ("Cookidoo: Shopping list") even when the source list loads after List Sync.

## 0.2.0

- Logo and icon (light and dark).
- Each group's device page lists its connected lists: one sensor per list says what it does in the group (Main list, Synced both ways, Read only), whether it can be read, and how many items it has.
- Recipe notes: an item that a Cookidoo recipe needs shows the recipe and how much of it is for that recipe, e.g. "1/4 gal for Creamy tomato soup" (the recipe name opens it in Cookidoo). Also when the item was on the list already. Read through the Cookidoo integration's own login, read only.
- Notes you write on an item yourself are never replaced.

## 0.1.0

- First release: groups of a main list, two-way lists and read-only lists; Last sync sensor and Sync now button.
- Read-only recipe lists (Cookidoo) are merged to one item per name with the amounts joined; a skip list (default: water) leaves out ingredients nobody buys.
