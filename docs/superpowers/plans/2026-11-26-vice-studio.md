# Vice Studio Implementation Plan

> Implement inline with superpowers:executing-plans and a final independent review.

**Goal:** Implement all eight approved interactive dashboard upgrades while keeping trading data prominent.
**Architecture:** Add a local vanilla-JavaScript studio module and stylesheet, embedded by the existing build script. Expose a narrow dashboard bridge for state, coin selection and chart rendering. Preserve server order validation and existing accounting.
**Tech Stack:** Python embed builder; vanilla JS/CSS/SVG; Canvas; Web Audio; Node tests; headless browser checks.
**Spec:** User-approved eight-item list in this chat: city map, arcade ticket, receipts, radio, themes, chart inspection/pinning/comparison, effects playground, saved draggable/resizable layout.

## Constraints and decisions
- Reuse existing Higgsfield animations; add original synthesized radio music without external streaming dependencies.
- Radio starts only after Play. Effects demos never place orders.
- Map is a stylized schematic of coin districts, not a geographic map.
- Charts show timestamped available samples; comparison uses aligned timestamps and percent change.
- Pin is a visual reference only, not an order or settlement target.
- Local preferences must tolerate malformed or unavailable storage.
- Preserve keyboard controls, mobile layout and reduced motion.
- Existing checkout is not a Git repository; keep a local backup, no commits.

## Tasks
- [ ] Test preference validation, chart nearest-sample/normalization and receipt totals before implementation.
- [ ] Create studio module and embed hooks; add district map with selection and open-position lights.
- [ ] Add budget chips and a live order preview to existing trade ticket.
- [ ] Add settlement receipts with historical replay and honest amount labels.
- [ ] Add original three-station Web Audio radio with volume, play/pause and equalizer.
- [ ] Add sunset/midnight/sunrise themes and effect reel/coin/neon variants.
- [ ] Add chart cursor, timestamp readout, visual reference pin and comparison chart.
- [ ] Add drag reorder, keyboard move buttons, chart height control and named layout save/load/reset.
- [ ] Run existing and new tests; browser-check all features at desktop and 390px; independent review and fixes.

## Review focus
Startup without data, stale/invalid history, invalid saved preferences, multi-coin layouts and result replay must not submit orders. Verify actual browser state and chart geometry, not only source text.
