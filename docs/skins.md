# Skins

A skin changes how lab looks, never what it does. Pick one in **Settings → You → skin**; it is saved to your account
(pref `skin`) and cached per device. `classic` is the stock look and stays the default.

## studio
- Real titles: section headers are 15px sans in ink (the `~/` prefix is hidden), sub-headings ("Policy", "Roll back")
  are separated with a dashed rule, the top bar shows the page name as a title.
- Every block is its own card (Settings sections, Overview table / alerts, KPIs), with 16px between them.
- The ticker starts off (Settings → ticker turns it back on).
- **Links** page (first in the rail): groups of links you add by hand. Edit → `+ group`, `add link`, drag a link to
  reorder or move it, ↑/↓ to order groups. A link has a name, url, note, icon (first letter, an emoji or a name from
  `icons.js`) and an optional **status from** object: its ●▲■ shows on the link and ⓘ opens it. **Services** lists every
  object a module offers an "open" link for. **import links (JSON)** takes this page's own export
  (a list of groups: `[{"title", "links": [{"name", "href", "desc", "icon"}]}]`, also as `{"groups": […]}`) or a dashboard layout whose pages hold
  `links` widgets (each becomes a group).
  Saved per account (prefs `links.groups`, `links.services`). No external requests: lab's CSP stays `'self'`.

## Making a skin
`ui/src/skins/<name>.css`, every rule under `:root[data-skin="<name>"]`, imported in `ui/src/main.js`; add the name to
the list in `lab.svelte.js` (`setSkin`/boot) and `views/Settings.svelte`. Use the tokens from `docs/design.md`.
