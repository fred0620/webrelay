A list row: an optional lead (avatar, icon), a title and meta on line one, a subtitle on line two, preview lines under them.

- Desktop scale `row-title` 12px / 600, `row-subtitle` 11.5px, `row-meta` 11px, all on 16px lines; on a phone screen it becomes an iOS row (17 / 15px).
- Real words only on the row the story is about; its neighbours are filler bars (`Bar`, `Text filler`) in `ss-ink-2`/`ss-ink-3`.
- `data-selected` or `data-hover` puts it on `ss-ink-1`; an unread dot hangs 7px left of the lead and never moves the row.
