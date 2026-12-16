# Book Lamp — Visual Language

This document is the single reference for how Book Lamp looks. Anything visual
should be traceable to a token or component named here. If a new colour, face or
shape is needed, add it here first, then use it.

The two sentences to hold in mind:

- **Material 3 mechanics** — tonal surfaces, elevation, state layers, a shape
  scale, motion tokens. The app is built from the same parts as a modern
  Material product.
- **The reading room** — the Reading History is an exhibition. Every book is an
  exhibit, mounted on a plinth with a wall label beside it, lit by the lamp.

## 1. The metaphor

| Term | Meaning in the UI |
| --- | --- |
| **The Reading Room** | The whole app shell: header, books, footer. |
| **Exhibit** | A single Book. Cards, list rows and the detail header are all mounts for an exhibit. |
| **Plinth** | The raised tonal panel an exhibit sits on (`surface-container-low`, elevation 1, brass hairline). |
| **Placard** | The wall label: title in the display weight, author, then small-caps metadata rows. |
| **Accession line** | The quiet metadata strip — year, ISBN, publisher — set in tabular figures. |
| **Condition chip** | Reading Status rendered as a condition tag: Completed / In Progress / Abandoned. |
| **The lamp** | Brand motif. Lamp green is the primary role; brass is the secondary rule/accent. |

## 2. Colour

Colour is defined once, as Material 3 roles, in `static/css/tokens.css`. Nothing
else defines colour values.

- **Forest** (`primary`) — the accent. Brand, primary actions, progress,
  Completed.
- **Amber** (`secondary`) — In Progress, and the quiet accent label.
- **Indigo** (`tertiary`) — occasional emphasis, highlight surfaces.
- **Error** — reserved for destructive actions and genuine failures only.
- **Neutral** (`surface*`) — white and cool grey, separated by hairlines rather
  than a stack of tonal tints. Dark theme is a neutral ink, not a warm brown.

Contrast targets: body text ≥ 4.5:1, large text and UI borders ≥ 3:1. Status is
never carried by colour alone — every condition chip has a text label.

## 3. Typography

One face: **Inter** (grotesque), served from this app's own assets, for every
role — `display`, `headline`, `title`, `body`, `label`, and every Book title.
The editorial and instrument voices are one instrument.

The MD3 type scale is unchanged in size. Headings are set slightly tighter than
the MD3 defaults, and labels use reduced tracking (`label-small` +
`--bl-tracking-placard`) rather than the wide placard spacing of the old serif
pairing. The variable font and its OFL licence live in
`book_lamp/static/fonts/`; there is no runtime request to a font host. A metric
fallback is declared beside the face so the swap cannot shift layout.

Numbers that sit in columns or change in place (counts, dates, page totals) use
`font-variant-numeric: tabular-nums` so they never jitter.

## 4. Shape, elevation and space

- **Shape** follows the MD3 corner scale (`--md-sys-shape-corner-*`). Exhibits
  use `corner-medium`; the big mounts use `corner-large`; buttons and chips are
  `full`.
- **Elevation** is quiet and neutral. Depth is carried by hairlines first;
  shadow is reserved for what genuinely floats (menus, modals, the FAB). Cards
  separate with a 1px border and darken that border on hover instead of lifting.
- **Space** uses the `--bl-space-*` scale (4 → 64). Page gutters come from
  `.page`; section rhythm from `.section`.

## 5. Motion

Motion is deliberately small: the data changes at most daily, so the interface
does not pretend to be live.

- Hover lifts one elevation level over `short2`/`standard`.
- Progress meters fill once on mount (`bar-grow`), not continuously.
- Everything respects `prefers-reduced-motion`.

## 6. Honesty about freshness

Reading Statuses change when a book is begun, completed or abandoned — at most
daily. The Dashboard therefore states its freshness plainly with an **as-of**
line ("Last entry MMM D, YYYY") rather than implying a live feed. There are no
streaks, no live counters and no auto-refreshing numbers.

## 7. Components

Defined in `static/css/components.css`:

| Component | Class | Notes |
| --- | --- | --- |
| Button | `.btn` + `.btn-primary` / `.btn-tonal` / `.btn-outline` / `.btn-text` / `.btn-danger` | `--btn-*` custom properties drive the variants. |
| Icon button | `.btn-icon` | 48px target, circular state layer. |
| Floating action button | `.fab`, `.fab-slot` | A screen's primary action; a pill that sticks to the foot of the page column. One per screen. |
| Chip | `.chip`, `.chip-status` | Filter chips and condition chips. |
| Field | `.field`, `.field-input`, `.field-label` | Labels above, warm container, brass focus ring. |
| Exhibit | `.exhibit` | The book card. Plinth + framed cover + placard. |
| Placard | `.placard`, `.placard-row` | Wall-label metadata. |
| Meter | `.meter`, `.meter-fill` | Status and rating bars. |
| Panel | `.panel` | A tonal section mount on the Dashboard. |
| Skeleton | `.skeleton-*` | Shimmer placeholders in the plinth's own shape. |
| Empty state | `.empty-state` | Dashed mount, one clear action. |
| Modal | `.modal-overlay`, `.modal` | Scrim + raised surface. |

## 8. Layout

- `.app-container` — the Reading Room frame (header, main, footer).
- `.page` — centred content column, max 1100px.
- `.site-header` — sticky, tonal, brass hairline bottom edge.

Breakpoints: 1100px (grid reflow), 900px (dashboard grid stacks), 640px (mobile
nav and single column). Touch targets stay ≥ 44px.
