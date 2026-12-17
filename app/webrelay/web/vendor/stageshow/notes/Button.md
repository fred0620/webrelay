A push button in five variants and three sizes (24 / 28 / 32px).

- **primary**: `ss-accent` fill, white label: the one action the moment is about. One per scene.
- **secondary** (default): `ss-surface` with an inset `ss-ink-4` ring, as most toolbar and form buttons are.
- **tertiary**: a quiet `ss-ink-2` fill. **ghost**: no fill until hovered (`data-hover`). **danger**: `ss-danger` fill.
- Radius `ss-radius-sm` (large: `ss-radius-md`); padding is fixed so a row never squeezes it, and the side with an icon pads 3px tighter.
- A cursor click marks it `data-pressed` (scale 0.97); the label never moves. A changing label crossfades through Roll and the button eases to its new width.
