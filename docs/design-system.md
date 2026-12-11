# RouteMind Fleet: design system

The admin dashboard's look, in one page. Tokens live in
`fleet-dashboard/styles/v3.css`; the parts are in `fleet-dashboard/components/ui`.
Pages use those parts. None of them draws its own button, field, tab or empty state.

## Direction: a transport control room, in daylight

The person using this is often not technical. They open the dashboard to answer
one question in a few seconds: "is everything OK, and what needs me?" So the design:

- **Says it in a sentence first, then shows the detail.** Today opens with
  "26 trips today. 1 needs you now." Data comes after the sentence.
- **Uses colour for state only.** Green means moving, fine or the main action.
  Amber means look at it. Red means call someone. Nothing is coloured for decoration.
- **Puts things on one surface, not in boxes.** Hairlines and space separate parts
  of a page. A box is used only where something floats (menus, dialogs, drawers)
  or where a map needs a frame.
- **Puts the work in one dark green rail** (organisation, search, menu, person,
  language, theme). The page itself stays white and calm. There is no top bar.
- **Has two signature elements**, both from the transport world:
  - the *stop line*: a trip's stops as dots on a line, filled as they are served;
  - the *day board*: a dispatcher board with one row per route, a bar per trip and
    a line for now.

## Type

| Use | Style |
|---|---|
| Latin | IBM Plex Sans 400/500/600, loaded with `next/font` |
| Arabic | IBM Plex Sans Arabic 400/500/600, loaded with `next/font` |
| Numbers | tabular everywhere (`.tnum`). Arabic UI uses Arabic-Indic digits. Bus numbers, plates and trip codes keep Latin. |
| Page title `.t-page` | 22px, 600 |
| Lead sentence `.t-lead` | 27px, 600 (Today's headline) |
| Section `.t-sec` | 15px, 600 |
| Label `.t-label` | 12.5px, muted |
| Figure `.t-num` | 26px, 600, tabular |
| Body | 14px; 13.5px secondary; 12.5px notes |

Arabic separator: "، ". English uses " · " or a full stop.

## Colour (light / dark)

All colours are RGB triplets used as `rgb(var(--x) / a)`.

| Token | Light | Dark | Meaning |
|---|---|---|---|
| canvas / surface | #FFFFFF | #101512 | the page |
| sunken | #F6F8F6 | #151B17 | hover band, quiet panels |
| line / line-strong | #E4E9E5 / #CCD4CE | #252E28 / #3A463E | hairlines |
| fg / body / muted / faint | #131E18 / #38453D / #5E6C64 / #8A968F | #EAF0EC / #C3CEC7 / #92A097 / #6C7A71 | text levels |
| accent-solid | #257C50 | #3AA76D (brand green) | moving, fine, main action |
| accent (text) | #1C7449 | #62C492 (brand sage) | |
| warn-solid | #D68E1B | #DC9D30 | look at it |
| bad-solid | #CB3A2D | #DE5448 | call someone |
| info-solid | #4A7EB0 | #5C92C4 | live, unread, planned |
| done | #A8C1B3 | #4E6559 | finished trips on the day board |
| rail | #0B100D (both themes) | | the menu rail |

Each status has `-solid` (marks), a text colour, `-soft` (backgrounds) and `-line` (borders).

## Space, radius, elevation

- Spacing on a 4px grid. Page gutter 36px on desktop; sections 24–32px apart; rows 11px top and bottom.
- Radius: 4px for chips, 5–6px for buttons, fields and map frames, 8px for menus and dialogs. Nothing is pill-shaped except dots.
- Elevation: none on the page. `--shadow-pop` for menus and drawers, `--shadow-dialog` for dialogs.

## Parts (components/ui)

PageHeader (title, one line of facts, actions, the section's tabs), Section, Tabs,
Segmented, FilterSelect, SearchBox, Field, Switch, Chip, Dot, Bus (plate), Avatar,
StopLine, Stat / StatRow (figure + what it is compared with), Spark, Empty
(what is missing + the next step), ErrorNote (with retry), Sk / SkRows (skeletons,
never spinners), Popover, Menu, Dialog, Confirm, Drawer, Pager.
`lib/confirm.tsx` replaces the browser's confirm box.

## Tables

`.tbl`: no outer box; header row in muted 12.5 with one strong line; rows separated
by hairlines; hover is a band that runs past the text margin. Fewer, merged columns:
the main value of a cell on top (`.main`), its detail under it (`.sub`).
Row actions are quiet icons. Delete turns red only on hover. A row that needs
someone gets a soft red band with a red edge (`tr.row-bad`).

## Maps

Mapbox light/dark, re-tinted so land, roads and water are quiet greys and greens.
The only strong colours on a map are ours. Buses are plates with a pointer and a
heading arrow, and glide between positions. The focused route has a white casing.
On a trip: the driven path is green, stretches over the limit are red, a signal gap
is a dotted grey line, and the planned route is dashed blue. Picking a driving event
highlights that stretch and fades the rest. Map controls follow the reading
direction (left in Arabic).

## Motion

120–180ms, ease-out, only for things that appear (menus, dialogs, drawers) and for
buses moving. Live dots pulse slowly. Everything respects `prefers-reduced-motion`.

## The never-AI checklist

Every screen is checked against this list:

1. No default component-library look: our own buttons, fields, tabs and tables.
2. No gradients, glows, glass, purple, sparkles or emoji.
3. No soup of icons: icons only where they carry meaning (menu, map, row actions).
4. Not every section in an identical rounded card: hairlines and space instead.
5. No centred hero headings or marketing lines. The title is the page's name; the first line is facts.
6. No vague labels ("Insights", "Overview"): name what it is ("Needs you now", "Finished, but worth a look").
7. Spacing with hierarchy: tight inside a group, generous between groups.
8. No decorative charts: every chart answers a question and has an axis or a comparison.
9. Every empty state says what is missing and gives the next step.
10. Same quality in Arabic and English, light and dark, and in both modules (University, School), each with its own words.

## Switching back

The new design is on by default. To bring back the old look:

- for everyone: set `NEXT_PUBLIC_DESIGN=classic` on Vercel and redeploy;
- for one browser: open any page with `?design=classic`; `?design=new` switches it back.

The old pages are kept unchanged in `fleet-dashboard/classic/`.
