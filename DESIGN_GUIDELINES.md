# llama-monitor design guidelines

## Purpose

The panel is a local control surface, not a marketing site. It should make the
running server, current preset, resource usage, and failure states legible at a
glance on desktop, tablet, and phone screens. Preserve the existing vanilla
HTML/CSS/JS architecture: no framework, build step, frontend package, or CDN
font dependency.

## Visual system

- **Background:** `#0d0d0d`; use the existing oklch tokens in
  `frontend/css/style.css` rather than introducing a second palette.
- **Surfaces:** flat white/2 cards with rounded-2xl corners. Do not add blur,
  shadows, glass effects, or decorative gradients.
- **Primary actions:** near-white buttons with dark text. Use the brand orange
  `#f65e00` sparingly for emphasis, not as a background for every card or
  button.
- **Semantic colors:** preserve the existing ok, warn, err, and info tokens.
  Color must reinforce text, not be the only carrier of meaning.
- **Typography:** system sans for interface copy and the bundled Geist Mono for
  logs, commands, paths, and numeric telemetry. Do not substitute a web font
  from a CDN.
- **Gradients:** none, except the existing select-chevron treatment explicitly
  allowed by the project theme.

## Layout and navigation

- Keep the top bar static; only the main content region scrolls. Include safe
  area bottom padding on mobile.
- The sidebar may collapse, but navigation must remain reachable by keyboard
  and by a labelled mobile control.
- Cards use consistent spacing and equal edges. Avoid nested card chrome and
  unexplained one-off margins.
- Never require horizontal scrolling on a phone. Wide telemetry or tables must
  wrap, shrink, or use an intentional scroll container without clipping the
  page.
- Test actual device viewport classes, including portrait and landscape, not
  just a resized desktop window.

## Responsive rules from the audit

- Stack multi-line warning banners instead of laying long messages out as
  flex-row items; allow long tokens to wrap with a zero minimum width.
- Keep phone error labels bounded (at most two lines) and put the complete
  message in the label title and panel error state. Do not let a long path or
  executable name consume the top bar.
- Use single-column analytics grids below `1500px`; use intentional short
  table headers on phones. Wide data may use an intentional inner scroll
  container, but the page itself must never scroll horizontally.
- Capture populated, empty, error, and interactive states at `1920x1080`,
  `1440x900`, `1280x800`, and `390x844`, then check portrait and landscape
  phone sizes as well. Inspect the actual rendered bounds, not just screenshots.

## Components and states

- Use the existing card, button, chip, banner, modal, form, table, and chart
  patterns. Do not introduce placeholder cards or dead controls.
- Loading uses the existing skeleton treatment. Empty, disconnected, error,
  and populated states must be distinct and readable.
- Server-provided strings belong in `textContent` or an escaping helper, never
  raw HTML interpolation.
- Buttons have meaningful labels; icon-only mobile controls retain an
  accessible name and tooltip/title.
- Modals must have a clear title, status, and dismissal path. A late response
  from an older operation must not reopen or overwrite a newer dialog.
- Charts and bars must handle missing, malformed, and non-finite values without
  rendering impossible percentages or throwing exceptions.

## Interaction and performance

- Prefer quiet micro-interactions and coalesced rendering (for example,
  animation-frame batching) over frequent layout reads or full-page rerenders.
- Keep polling bounded and avoid duplicate requests for the same state.
- Ignore stale asynchronous responses by operation or request generation.
- Respect reduced-motion preferences where animation is introduced.
- Preserve the service-worker network-first shell behavior; never cache live
  API responses as though they were static application data.

## Verification checklist

Before accepting a UI change, check every affected page at desktop, tablet,
and phone sizes in both orientations where applicable. Verify:

1. `document.documentElement.scrollWidth <= viewport width`.
2. No card, control, label, or table is clipped or overlaps another control.
3. Populated, empty, error, disconnected, and interactive states are usable.
4. The browser console has no unexplained errors.
5. Keyboard focus, accessible names, and modal dismissal still work.
