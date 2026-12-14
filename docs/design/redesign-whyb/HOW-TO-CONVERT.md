# Converting one screen to the WHYB look (D-1129)

The look is already built and switched off. A route wears it once it is listed in `CONVERTED`
(`apps/web/src/lib/look.ts`): canvas, white menu, short bar, colours, chips, buttons, dialogs and tables then
change by themselves. You do the layout. See every piece at `/look-kit` (development only) and the picture in
`reference.png`.

## What must never change
- **Campaigns**: `/c/*/campaigns/**` and admin's Campaigns tab. `LEFT_ALONE` keeps them out whatever you list. Do not edit a
  file under a `campaigns/` folder. A shared file they also draw (the list is in your lane's map): tokens,
  `data-*` hooks, or a `useLook()` branch whose old arm stays exactly as it was.
- Every feature, control, filter, column, figure, notice, state, deep link, keyboard shortcut, `aria-` label and
  word on the screen's **keep list** in `map/<lane>.md`. Moving is fine, dropping or rewording is not.
- What the server is asked: no new read, no invented figure. A summary uses numbers the screen already has.

## Steps
1. Read the screen's entry in `map/<lane>.md`. Photograph the screen before you start.
2. Add the route to `CONVERTED`. `{ path: "/c/*/calls" }` covers the pages under it; add `exact: true` for one page
   only (the dashboard is `{ path: "/c/*", exact: true }`). List a page only when it is converted.
3. Put `<PageTop summary actions />` first and the rest in one `<PageStack>`. Replace pieces by the table below.
4. Check it (last section). Commit the screen on its own.

## Which piece for what
| You have | Use |
|---|---|
| The page's title, description, main button | `PageTop` (`console/pageTop`): `title` only for a record's own name, one `summary` sentence with figures in `<b>`, `summaryPending` while it loads, `status`, `actions`, `back`. The shell prints the `h1` (an `h2` under a client's name in admin), so delete any `h1` and the top-level `PageHeader` of the screen |
| A page's outer `space-y-*`, `max-w-*`, `ADMIN_PAGE*` | `PageStack` (`console/panel`), full width. Cap sentences with `max-w-prose`, not the page |
| Main part and side part | `PageColumns side={...}`; `sideFirst` when the side holds what must be done; `mixed` with `InOrder place={n}` round every block when the two columns interleave on a phone (the dashboard) |
| A headed block | `<Section panel title>`. Say it on every block that has no frame of its own |
| Sections inside a panel | `PanelSections`, with `headingLevel={3}` inside. A panel in a panel draws no second box |
| A rounded box written by hand, `Card` | `Section panel` |
| A table | `DataTable`: in a panel, or alone on the canvas, where it frames itself. Do not wrap it in a padded or bordered `div` |
| A failed read | One `ProblemNotice` in a `Panel`, with `what` (the screen's own name for what did not load) and `note` (what that does not mean). Not a second notice under it |
| A loading outline | `Skeleton` in a `Panel` |
| A list of things with a button each | `ActionRows` + `ActionRow`. `to` makes the whole row the link, with `RowActionFace` drawn as its button; `when` is its time; `status` is a state on the name's own line, at its end, for a narrow list whose states are long words ("Agents now"); `wide` for a list as broad as the page, which then stands in columns |
| A filter row | `SegmentedControl`. With more than four options, or long words, it becomes separate labels by itself: they wrap from 640px, and on a phone they are one strip that fades while more is hidden. Do not add `scroll-shadow-x` or `overflow-x` round it |
| How a call or lead came out | `ResultChip` with `lib/resultTone` (`callResult`, `stageResult`, `callbackFamily`, `insightFamily`, `owedFamily`). Always with its word. Never pick a colour from a label |
| A lead's stage that can be changed in place | `StageChipSelect` (`leads/StatusSelect`): the stage's chip, still the native select. A person's last call: `LastCallChip` |
| A record's name edited in place | `PageTop titleControl={<InlineEdit/>}` with `title` beside it |
| A table column only for a wide screen | `hideBelow: "xl"`, and the same facts under the first column's words |
| The state of an agent, number, line | `StatusPill`, unchanged: it becomes a chip |
| An agent's name in a row, list or title | `AgentName`, or `AgentMark` beside the name. In admin, wrap the screen in `AgentRoster` only if it already reads that client's agents |
| A chart | Straight into a `Panel` with `heading={2}`: the chart prints its own heading, "Show as table" on that row and the legend under it. Not `hideTitle` inside a `Section panel` |
| A chart row or line per agent | `useAgentColour()` (`console/agentMark`): the colour of that agent's mark |
| Bars by result | `BarChart` series `color: RESULT_FILL.won`; `maxBarWidth={80}` for a week |
| Long pages that fold | `FoldPanels` + `FoldPanel` (remembers open and closed under the same key as the old fold) |
| Markup that must differ | `useLook()` in a client component |
| Live calls, "Needs you", "Test call" | as today. They are not results and not chips |

One filled button on a page. Do not write `bg-*-soft` grounds by hand, raw colours, shadows or `font-medium` (Nilo has no 500,
so it shows as regular: say `font-semibold` or nothing).

## Spacing: already decided, do not add any
| | 640px and wider | phone |
|---|---|---|
| Page gutter (the shell) | 32 from 1024px, 16 below | 16 |
| Between page blocks, and between columns | 20 | 20 |
| Panel padding, sides / top and bottom | 20 / 18 | 16 / 16 |
| Panel heading to its content | 12 | 12 |
| Between sections in one panel | a hairline, 18 each side | 16 |
| Table cell | 12 at the sides, 12 above and below | a card per row |
| Folding panels | 12 apart | 12 |

- Words in a panel, its table, its list and its figures all begin on the heading's left edge. The table reaches past
  the padding by itself so that they do.
- So inside a panel: no `px-*`, `p-*` or outer `border-y` on a wrapper, no margin on the last child. Between the items of one block
  use `space-y-3` (related) or `space-y-4`. A filter row sits with its list in one `space-y-3` block.
- Text beside a panel's title (`Section action`) wraps under it on a phone by itself; so does a `FoldPanel` hint.
- Blocks that may draw nothing share one `Panel className="space-y-3 empty:hidden"` (the dashboard's notices), so no empty box or double gap is left.
- A wrapper between `PageStack` and its panels breaks the 20px gap unless it is itself a `flex flex-col gap-(--panel-gap)`.

## Prove it
1. `node D:/Agency/calevate/.claude/ui-look/padding.mjs http://localhost:3081/c/sri-clinic/calls --list`
   measures 1440, 1024 and 375px: words nearer than 12px to a panel's edge, unequal sides, doubled padding, boxes in boxes, wrong gaps,
   cut or split words, sideways scrolling. It must find nothing, or you must be able to say why a line is right. Open each
   dialog and drawer too: `--click "text=New line"`.
2. Compare every item of the keep list with the new screen, by hand, in each state (loading, empty, error, refused, read only).
3. `npx tsc --noEmit`, `npx eslint <files>`, and the tests that name the screen. A failing query for a label or a role usually
   means something was lost: restore it rather than edit the test. Change a test only where the look itself is what it pins, and say so.
4. Look at it at 1440, 1024 and 375px, with a long Telugu name and a large rupee figure in it.
5. Open Campaigns: it must look as it did.

Servers: `uil-api` (8081) and `uil-web` (3081) in `D:/Agency/calevate/.claude/launch.json`; sample data in `.claude/ui-look/`.
