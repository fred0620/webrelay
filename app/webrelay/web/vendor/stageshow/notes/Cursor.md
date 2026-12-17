The macOS cursors the stage draws, switching by the `data-cursor` of whatever they cross.

- Kinds: pointer, ibeam, crosshair, hand, open, grab, wait, resize-ns, resize-ew, resize-nwse, resize-nesw.
- Styles on the stage's `cursor` prop: `real` (default), `large` (1.5×), `circle` (iPad pointer), `touch` (a finger on a phone: a dot only where it taps), `arrow` (an illustrated arrowhead).
- `ripple: true` sends a ring from each click; `idle` fades a resting cursor. Never the macOS arrow on a phone.
