The canvas every demo is built on: a design-size scene that scales to fit, a scene state changed by a script, and the cursor and keycaps drawn over it.

- `width`/`height` design size; `compact={{ below, width, height }}` a second, tighter design for narrow containers.
- `initial` state, `script(a: Act)` loops while on screen (`play`: loop, once, hover); `poster` is the still shown under reduced motion or with no script.
- Children are `(state, rect, layout) => JSX`; `rect(name)` measures any `data-target`.
- Look: `theme` (light, dark, blueprint, glass), `palette` (accent, mono), `fidelity`, `greys="cool"`, `tokens={{ '--ss-accent': … }}`, `accent`, `ground="orbs"`.
- `cursor={{ at, kind, style, ripple, idle }}`; `keys` places keycaps; `specimen` for catalog sheets, `unframed` when the developer asks for no framing.
- Act: `set`, `put`, `snap`, `wait`, `move`, `click`, `drag`, `type`, `key`, `scroll`, `stagger`, `mark`, `rect`, `caret`.
