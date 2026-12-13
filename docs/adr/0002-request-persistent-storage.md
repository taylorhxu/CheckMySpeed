# 2. Ask the browser to keep saved limits

- **Status:** Accepted
- **Date:** 2026-12-13
- **Builds on:** [ADR 1](0001-store-looked-up-limits-in-indexeddb.md)

## Context

ADR 1 stores looked-up speed limits in IndexedDB. That storage is "best effort" by default, so the browser may delete it without asking:

- **Safari** (iPhone, iPad and Mac) deletes a site's script-written storage, IndexedDB included, after 7 days without a visit.
- **Chrome, Edge and Firefox** may evict it when the device is short of space.
- Any browser deletes it when the person clears site data.

If someone checks their drives less than once a week on Safari, the saved limits would usually be gone, which defeats ADR 1.

## Decision

After limits are saved for the first time, call `navigator.storage.persist()` to ask for persistent storage. Check `navigator.storage.persisted()` on page load first, and skip the request if storage is already persistent.

- The request runs only after a successful save, which follows the person pressing **Look up limits online**. Browsers that show a prompt (Firefox) only show it at a moment that makes sense, and visitors who never look anything up are never asked.
- The browser decides. Chrome and Edge usually grant it quietly based on how much the site is used (bookmarked, installed, visited often). Firefox asks the person. Safari's support and behaviour vary by version.
- The saved-limits note shows the result: "kept until you forget them" if granted, or "Your browser may clear them if you don't visit for a while" if not.
- If the API is missing or throws, nothing changes and saving still works as in ADR 1.

## Consequences

- Where granted, saved limits survive storage pressure and Safari's 7-day rule. They are removed only by **Forget saved limits** or by clearing site data.
- Where refused, behaviour is the same as before, and the page says so.
- Persistent storage applies to the whole site's storage, but the site stores nothing else between visits, so it covers only the saved limits.
- On Safari, the most reliable way to keep the data is still visiting at least once a week, or adding the site to the Home Screen.
