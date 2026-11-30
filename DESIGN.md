---
name: PodVault (app)
description: The web interface of a self-hosted podcast archive. Dark, dense, status-first.
colors:
  vault-black: "#0b0d10"
  panel: "#14171c"
  sidebar-panel: "#0e1116"
  row-hover: "#12151b"
  hairline: "#1f242c"
  hairline-strong: "#262b35"
  input-well: "#0d1014"
  code-well: "#161a21"
  text: "#e9ebee"
  text-muted: "#9aa1ab"
  text-dim: "#8a919c"
  text-faint: "#7b828d"
  signal-blue: "#5b8def"
  signal-blue-hover: "#7aa4f5"
  signal-blue-tint: "rgba(91,141,239,0.14)"
  signal-blue-edge: "rgba(91,141,239,0.45)"
  on-accent: "#0a0c10"
  archived-green: "#3fb27f"
  archived-green-tint: "rgba(63,178,127,0.14)"
  attention-amber: "#e0a13a"
  attention-amber-tint: "rgba(224,161,58,0.14)"
  failure-red: "#e0524a"
  failure-red-tint: "rgba(224,82,74,0.14)"
  extra-violet: "#8b7cf0"
  extra-violet-tint: "rgba(139,124,240,0.14)"
typography:
  title:
    fontFamily: "IBM Plex Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "15px"
    fontWeight: 600
    letterSpacing: "-0.01em"
  section:
    fontFamily: "IBM Plex Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "1.05rem"
    fontWeight: 600
  body:
    fontFamily: "IBM Plex Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "13px"
    fontWeight: 400
  table:
    fontFamily: "IBM Plex Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "0.9rem"
    fontWeight: 400
  label:
    fontFamily: "IBM Plex Sans, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    letterSpacing: "0.06em"
  stat:
    fontFamily: "IBM Plex Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "26px"
    fontWeight: 400
    letterSpacing: "-0.02em"
  data:
    fontFamily: "IBM Plex Mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "12px"
    fontWeight: 400
rounded:
  code: "4px"
  input: "6px"
  control: "8px"
  card: "12px"
  pill: "999px"
spacing:
  xs: "8px"
  sm: "12px"
  md: "16px"
  lg: "24px"
components:
  button-primary:
    backgroundColor: "{colors.signal-blue}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "9px 15px"
  button-primary-hover:
    backgroundColor: "{colors.signal-blue-hover}"
    textColor: "{colors.on-accent}"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "9px 15px"
  button-danger:
    backgroundColor: "transparent"
    textColor: "{colors.failure-red}"
    rounded: "{rounded.control}"
    padding: "9px 15px"
  button-small:
    padding: "6px 12px"
  card:
    backgroundColor: "{colors.panel}"
    rounded: "{rounded.card}"
    padding: "1.25rem"
  stat-card:
    backgroundColor: "{colors.panel}"
    rounded: "{rounded.card}"
    padding: "16px"
  input:
    backgroundColor: "{colors.input-well}"
    textColor: "{colors.text}"
    rounded: "{rounded.input}"
    padding: "0.5rem 0.7rem"
  nav-item:
    textColor: "#c9ced6"
    rounded: "{rounded.control}"
    padding: "8px 10px"
  nav-item-active:
    backgroundColor: "{colors.signal-blue-tint}"
    textColor: "{colors.signal-blue}"
  chip-ok:
    backgroundColor: "{colors.archived-green-tint}"
    textColor: "{colors.archived-green}"
    rounded: "{rounded.pill}"
    padding: "3px 9px"
  chip-warn:
    backgroundColor: "{colors.attention-amber-tint}"
    textColor: "{colors.attention-amber}"
    rounded: "{rounded.pill}"
    padding: "3px 9px"
  chip-err:
    backgroundColor: "{colors.failure-red-tint}"
    textColor: "{colors.failure-red}"
    rounded: "{rounded.pill}"
    padding: "3px 9px"
  pill-filter-active:
    backgroundColor: "{colors.signal-blue-tint}"
    textColor: "{colors.signal-blue}"
    rounded: "{rounded.pill}"
    padding: "6px 12px"
---

# Design System: PodVault (app)

Source of truth: the `<style>` block in `podvault/web/templates/base.html`. Page templates add small local styles but reuse these classes. The website (PodVault-web) has its own DESIGN.md; this file governs the app only.

## Overview

**Creative North Star: "The Archive Console"**

PodVault's interface is a calm operator's console for an archive that mostly runs by itself. The user arrives occasionally, scans what changed, fixes what needs fixing, and leaves. So the screen is dense, legible and status-first: every surface answers "is my archive complete and intact?" before it offers anything else.

The world is a single dark theme built from near-black blue-grey panels separated by hairlines, not shadows. One blue accent marks what you can act on and where you are. Green, amber and red are reserved for archive state (archived, needs attention, failed). IBM Plex Sans carries the interface; IBM Plex Mono carries facts: versions, sizes, durations, counts, paths, URLs.

This is an Operate surface. Ambition shows as precision: consistent controls, predictable placement, honest status. Every change must keep the UI working end to end on desktop and on phones (layouts restack under 860px), with keyboard focus visible everywhere. The app is server-rendered Jinja with full page reloads and small vanilla scripts; design within that.

**Key Characteristics:**
- Dark only; no light theme exists.
- Hairline-separated flat panels; shadows only on floating elements.
- One action color (blue), three state colors (green, amber, red), one extra (violet) for secondary categories.
- Plex Sans for UI, Plex Mono for data.
- Compact sizes (12–15px UI text) tuned for scanning lists of many podcasts and episodes.
- Text glyphs (▦ ↓ ◴ ◷ ▤ ⚙ ▶ ⏸ ✕ ✓) instead of an icon library.

## Colors

A near-black, slightly blue-cool neutral ramp with one saturated blue for action and a strict traffic-light set for state.

### Primary
- **Signal Blue** (signal-blue): primary buttons, the play button, progress fills, links, the active nav item and active filter pills (on its 14% tint with a 45% edge), focus rings. Text on a solid blue fill uses on-accent near-black, never white.

### Secondary
- **Archived Green** (archived-green): downloaded, healthy, success toasts and flashes.
- **Attention Amber** (attention-amber): missing, pending action, low disk, warnings.
- **Failure Red** (failure-red): failed jobs, corrupt files, destructive buttons (outlined, never filled).

### Tertiary
- **Extra Violet** (extra-violet): a secondary category chip when blue would read as "actionable". Use sparingly.

### Neutral
- **Vault Black** (vault-black): page background.
- **Panel** (panel): cards, stat cards, search field, toasts.
- **Sidebar Panel** (sidebar-panel): the sidebar, slightly darker than cards.
- **Row Hover** (row-hover) and nav hover (#171b22): hover backgrounds.
- **Hairline / Hairline Strong** (hairline, hairline-strong): borders between rows and around cards; the stronger one for inputs, secondary buttons and floating elements.
- **Input Well / Code Well** (input-well, code-well): recessed backgrounds for fields, progress tracks and inline code.
- **Text** (text): primary text. **Muted** (text-muted, 6.9:1 on panel): secondary text. **Dim** (text-dim, 5.6:1 on panel): table headers, stat labels, hints, placeholders. **Faint** (text-faint, 4.6:1 on panel): version strings, slugs and footer metadata. All three secondary greys pass 4.5:1 on every surface; keep it that way when adding one.

### Named Rules
**The State Is Sacred Rule.** Green, amber and red mean archive state and nothing else. Never use them for decoration, branding or emphasis.

**The Tint Not Fill Rule.** Status chips, flashes, active pills and the active nav item use the 14% tint of their color with full-strength text. Solid fills are only for the primary button and the play button.

## Typography

**Display Font:** none; the app has no display type.
**Body Font:** IBM Plex Sans (400, 500, 600, 700, self-hosted in `/static/fonts/`), falling back to the system UI stack.
**Label/Mono Font:** IBM Plex Mono (400, 500, 600), falling back to ui-monospace.

**Character:** A technical, slightly mechanical pairing. Sans makes the interface readable; mono marks anything a machine produced or you might copy.

### Hierarchy
- **Title** (600, 15px, -0.01em): the topbar page title, beside a 12.5px dim subtitle.
- **Section** (600, 1.05rem): card headings (`h2`).
- **Body** (400–500, 12.5–13.5px): buttons, nav items, toasts, form text.
- **Table** (400, 0.9rem): episode and podcast rows; headers are 600, 0.75rem, uppercase, 0.04em, dim.
- **Label** (600, 12px, 0.06em, uppercase): stat labels.
- **Stat** (mono 400, 26px, -0.02em): big numbers in stat cards, optionally green/amber/blue.
- **Data** (mono, 12px): versions, durations, sizes, slugs, job details.

**The 12px Floor Rule.** No text below 12px, however secondary.

### Named Rules
**The Mono Means Machine Rule.** Use Plex Mono for values (numbers, sizes, times, versions, paths, URLs, template variables), never for prose or headings.

## Layout

A fixed shell: a 236px sticky sidebar on the left, a 60px sticky translucent topbar (title, search, "+ Add podcast"), and content capped at 1320px with 24px padding. Bottom padding of 132px leaves room for the fixed player bar, which spans the content width.

Grids: stat cards in `repeat(auto-fit, minmax(180px, 1fr))` with 12px gaps; cover cards in `repeat(auto-fill, minmax(224px, 1fr))` with 18px gaps. Rows use flex with 8px gaps and wrap.

Under 860px: the sidebar becomes an off-canvas drawer (☰, Esc closes) that carries the search field; the topbar search hides; the cover grid becomes two columns; content padding drops to 16px; toasts stretch to 16px from each edge; every control is at least 44px tall. List rows (episodes, schedule, activity, search hits) are CSS grids with named areas that restack into two or three lines instead of shrinking columns. The player becomes one compact bar (cover, title, −15 ▶ +30) over a full-width seek line.

Spacing rhythm is 8 / 12 / 16 / 24px, with 1.25rem between cards.

## Elevation & Depth

Flat by default. Depth comes from tonal steps (vault-black → sidebar-panel → panel) and hairline borders. Only floating elements get a shadow or blur.

### Shadow Vocabulary
- **Float** (`box-shadow: 0 10px 28px rgba(0,0,0,0.4)`): toasts and the job strip.
- **Glass bars** (`backdrop-filter: blur(8px)` on the topbar at 92% opacity; `blur(10px)` on the player bar at 97%): sticky and fixed bars over scrolling content.

### Named Rules
**The Hairline Rule.** Cards and panels separate with a 1px border, never with a shadow. A shadow means "this floats above the page".

## Shapes

Gentle, consistent rounding: 4px for inline code, 6px for inputs and small selectors, 8px for buttons, nav items and the brand mark, 12px for cards, stat cards and cover art, and fully round for chips, pills, toggles, progress bars and the play button. Cover art without an image gets a stable diagonal-stripe gradient derived from the podcast name (`cover_gradient()` in `web/templating.py`).

## Components

### Buttons
- **Shape:** gently rounded (8px).
- **Primary:** solid Signal Blue with near-black text, 600 weight, 13px, 9px × 15px. Every `<button>` is primary by default.
- **Hover / Focus:** hover lightens to signal-blue-hover; focus shows a 2px blue outline offset 2px.
- **Secondary:** transparent with a hairline-strong border, text color, 500 weight; hover fills #171b22.
- **Danger:** transparent with a 40% red border and red text; hover adds a 10% red tint. Never a solid red button.
- **Small:** 6px × 12px, 12.5px text.

### Chips
- **Style:** pill-shaped, 12px mono, 600 weight, 14% tint background with full-strength text, optional 5px dot in the current color.
- **State:** ok, warn, err, dim (neutral), accent, purple.

### Badges and flashes
- **Badges:** pill, 12px, 600: downloaded (green), missing (amber), pending (neutral).
- **Flashes:** 8px radius, tinted background with a 30% border, at the top of content.

### Cards / Containers
- **Corner Style:** 12px.
- **Background:** panel.
- **Shadow Strategy:** none (see Elevation).
- **Border:** 1px hairline.
- **Internal Padding:** 1.25rem for cards, 16px for stat cards.

### Inputs / Fields
- **Style:** input-well background, hairline-strong border, 6px radius, 0.88rem text.
- **Toggle:** 34 × 20px switch; track hairline-strong, blue when on; the knob moves 14px.
- **Pill radio:** mono 11.5px segmented options that take the blue tint when checked.

### Navigation
- **Sidebar:** brand mark (28px blue square, "P" in mono) with name and version; nav items 13.5px, 500 weight, a 16px text glyph, 8px radius; hover #171b22; active uses the blue tint and blue text. Account and sign-out at the bottom.
- **Mobile:** off-canvas drawer under 860px.
- **Filter pills:** pill-shaped, dim text, hairline-strong border; active takes the blue tint and edge.

### Library health line (signature)
The Library's first element: one row (dot, title, detail, action) that answers "is my archive complete and intact?". Red tint and title for corrupt files, amber for missing ones (with *Fix in Storage →*), green dot and title for *Archive intact* (with when the checksums were last checked and *Check again*), neutral for *Not checked yet* and *Nothing downloaded yet*. The figures (podcasts, downloaded of total, size, queue) follow as one muted line with mono numbers, not as cards. *Add podcast* is a collapsed `<details>` once there's a library.

### Player bar (signature)
Fixed to the bottom across the content width: cover (48px, 9px radius), title and podcast in mono, centered transport (⏮ −15 ▶ +30 ⏭) with a 34px round blue play button, a 4px seek bar with a white knob, mono elapsed/remaining times, and a speed toggle (1.0× to 2.0×). It remembers each episode's position per browser.

### Confirm dialogs
Native `<dialog class="confirm">` (Esc closes, focus starts on the safe choice): panel background, hairline-strong border, 12px radius, float shadow, 55% black backdrop. Title 15px/600, body 13px muted that states what will happen in plain words (sizes, counts), actions right-aligned with the safe choice first. Used for bulk download, replacing an archived copy and removing a podcast.

### Toast and job strip (signature)
Floating bottom-right panels with the float shadow. Toasts show ✓/✕/ℹ in the state color; success and info hide after 6s, errors are `role="alert"` and stay until dismissed. The job strip shows a pulsing blue dot for a running job, label, mono detail, a 64px progress bar, "View queue" and "Cancel".

## Do's and Don'ts

### Do:
- **Do** take every color, radius and size from the `:root` variables and shared classes in `base.html`; add a variable there before adding a one-off value.
- **Do** test every UI change on desktop and at phone width (under 860px), with keyboard only, and with the player bar and a toast open.
- **Do** add `{{ csrf_field() }}` to every new POST form and `window.podvaultCsrfHeaders()` to every background POST.
- **Do** show state in words plus color (chip text, toast message), never color alone.
- **Do** use Plex Mono for values and Plex Sans for everything else.
- **Do** put anything that replaces or deletes archived data behind a confirm dialog, and enforce it on the server too.
- **Do** build new list rows as grids with named areas so the phone layout can restack them.
- **Do** color a count only when it's above zero; a zero is neutral text.

### Don't:
- **Don't** add a light theme, a JS framework or an icon font; the app is dark, server-rendered and uses text glyphs.
- **Don't** use green, amber or red for anything but archive state.
- **Don't** go below 12px or below 4.5:1 for any text, and don't hide an input with `display:none` (it leaves the tab order); use `.visually-hidden`.
- **Don't** add shadows to cards or panels.
- **Don't** fill a button solid red; destructive actions are outlined.
