# WebRelay Flow YAML Specification (`flow.yaml`, v1)

This specification defines the complete format of a WebRelay 0.5.0 batch data-collection flow (`flow.yaml`).
Write **only valid YAML** using English keys. Field names, descriptions, and variable names may be in Traditional Chinese.

## Writing Rules

1. Use the safe YAML subset only: **no anchors (`&`), no aliases (`*`), no explicit tags (`!`, `!!`), and no duplicate keys**. Maximum file size: 200 KB.
2. Unknown keys are validation errors. Do not invent keys.
3. The display name comes from the folder name; **do not include a `name` key**.
4. `id` must be 12 lowercase alphanumeric characters (`^[a-z0-9]{12}$`). Keep the existing `id` when editing.
5. File paths (`source.path`, `output.table.template`) must be relative paths inside the flow folder (e.g. `files/list.xlsx`). Never use `..`, absolute paths, or drive letters.
6. Except for a confirmed full URL column, URL templates (`items.url`) must start with `http://` or `https://`. **Do not put variables in the host name.** Variable values are percent-encoded.
7. Regular expressions are limited to 500 characters and a 1 second execution timeout per match. Avoid nested quantifiers such as `(a+)+$`.
8. Preserve leading zeros (e.g. `00123`) by leaving the field `type` as `text` (default).
9. Unparseable or ambiguous dates (such as `03/04/2026`) become `undecided` (`無法判斷`) unless `format` is explicitly set (e.g. `format: "%d/%m/%Y"`).

## Top-level Keys

| Key | Required | Description |
|---|---|---|
| `webrelay` | yes | Always `1` |
| `id` | yes | 12 lowercase alphanumeric characters |
| `description` | no | Short human-readable summary |
| `system` | yes | Must be `web` |
| `start` | page: yes | `{url: "https://example.com/..."}` |
| `inputs` | no | Questions asked on each new run, e.g. `{年度: {label: 年度, default: "115"}}`. Use `{年度}` in templates. |
| `enter` | no | Page steps after opening `start.url`, before collecting items |
| `items` | yes | Item source: `from: page` or `from: list` |
| `pick` | no | Selection rules (`mode`, `match`, `where`, `order`, `limit`, `only_new`) |
| `each` | yes | Page steps and actions, including at least one `read`, `read_table` or `download` |
| `output` | no | Excel table output (`table: {file, columns, template}`) |
| `run` | no | `{trial: 3, stop_after_failures: 3, delay_ms: 0}` |

## `items`

### Mode A: `from: page`

- `row`: CSS selector matching one element per item (e.g. `"table#files tbody tr"`).
- `frame`: optional iframe selector if the list lives inside an iframe.
- `fields`: mapping of `{欄位名稱: FieldSpec}` relative to `row`. Use `css: ""` for the row itself.
  - `attr`: optional, defaults to visible text. Allowed: `href`, `src`, `title`, `value`, `alt`, `data-*`.
  - `type`: `text` (default), `number`, `integer`, `date`.
  - `format`: explicit `strptime` format for ambiguous dates (e.g. `"%d/%m/%Y"`).
  - `clean`: ordered list of cleaning steps.
- `group`: optional, when the items sit in groups such as weeks. `{css: "div.week", name: {css: "h2"}}` gives every item the text field `組別`, read inside the group's box. Use `attr: aria-label` in `name` to read an attribute. If the headings are siblings before the items or groups, add `before: true`. Filter with `{field: 組別, op: is, value: 第 5 週}`; no condition means every group. Do not define your own field called `組別`.
- `examples`: written by the app (`wanted`, `unwanted`, `chosen`). Keep it unchanged; never invent it.
- `more`: optional pagination or scroll loading (pick one, never both):
  - `{next: "a.next", max_pages: 50}`
  - `{next: "a[href]", text: "下一頁"}`: with `text`, the control is the visible `next` element whose text, label or title is exactly that (arrows and numbers removed), nearest to the list. `size` (optional) is the number of rows on a full page; a shorter page that still has a next page is waited for. Written by the app.
  - `{scroll: true, max_items: 5000}`
- `key`: non-empty list of field names uniquely identifying an item.

### Mode B: `from: list`

- `source`: `{kind: paste}` or `{kind: excel, path: "files/list.xlsx", sheet: "代碼"}`.
- `url`: template URL with `{欄位}` variables in path/query only. For a full URL column, use `url: "{網址}"` with `hosts: [example.org, example.com]` listing only explicitly confirmed hosts.
- Omit `url` for forms. Specify `start.url` and use page steps in `each`. The default `run.between_items: reload` replays `enter`. Use `stay` only after a successful trial on a reusable form.
- `key`: non-empty list of column names.

## `pick`

Evaluation order: `key` dedup → `where` conditions → `only_new` → stable `order` (unparsed last) → `limit`.

- `mode`: `all` | `rules` | `ask`
- `match`: `all` | `any`
- `where`: list of `{field, op, value}`:
  - `text` ops: `is`, `contains`, `starts_with`, `ends_with`, `regex`, each with `not_` prefix; `empty`, `not_empty`.
  - `date` ops: `within` (`7 days`, `2 weeks`, `3 months`), `this_month`, `last_month`, `between` (`[start, end]`), `before`, `after`.
  - `number` ops: `gt`, `gte`, `lt`, `lte`, `between` (`[low, high]`).
- `order`: `{by: 欄位名稱, desc: true|false}`.
- `limit`: positive integer.
- `only_new`: `{retry_failed: true|false}` (omit to ignore history).

## `clean` Steps

Applied in order before `type` conversion:
- `trim`
- `digits`
- `{after: "NT$"}`
- `{before: "元"}`
- `{replace: ["old", "new"]}`
- `{regex: "(PO\\d+)"}` (uses group 1 if present, else whole match)
- `{date: "%Y/%m/%d"}` (or `YYYY/MM/DD`)

If `after`, `before`, `regex`, `date`, or `type` conversion fails, the cleaned value becomes empty and the original value is flagged.

## Page steps in `enter` and `each`

Each step has one key. Supply a CSS selector, optional iframe selector (`frame`) and optional matching `text` or `label`. Never target password fields.

- `click: {css: "#search", text: 查詢, then: tab}`. Use `same`, `tab` or `none` for the observed navigation. Include the button's `title` when available. Check text, value, aria-label, title, label and the final selector component for possible writes. Match Chinese substrings and English words split on punctuation and camelCase, ignoring case. For possible writes, stop and ask. Only include the step with `query: true` if the user explicitly confirms that it only queries. Optional `state: on | off` for a checkbox: it is clicked only when it is not in that state yet. Optional `like: "li[role=option]"`: used only when `css` finds nothing, for an element of that kind with exactly the same `text`, if there is only one. Optional `chooses: true` for a click on a suggestion after `fill`: `text` may then be a variable such as `"{代碼}"`, found inside the suggestion. `value: ""` in `fill` empties the field. For `key: Enter`, give the words of the button that it submits in `submits`; if they look like a write, ask, and add `query: true` only after the user confirms.
- `fill: {css: "#code", value: "{代碼}"}` and `select: {css: "#year", value: "{年度}"}`. Select by label first, then by value.
- `key: {css: "#code", value: Enter}` accepts Enter, Tab or Escape.
- `wait: {css: "#result", no_data: "#empty"}` waits up to 30 seconds. The optional no-data marker ends the current item successfully.
- `pause: {message: 請輸入驗證碼}` waits for the person to continue.

## `each` Actions

- `open`: `{field: 連結}` or `{css: "a.detail"}`, with `then: same | tab | none` (default `tab`).
- `read`: `{金額: {css: "#total", clean: [{after: "NT$"}, digits], type: number}}`.
- `download`: `{css: "a.pdf"}` or `{field: 連結}`, with optional `filename: "{原檔名}_{日期時間}"` and `then: download | same | tab | none`.

- `read` field names must be unique across list and read fields. Missing selectors are flagged. An existing empty value stays empty.
- `find` (in `open` and `download`) and `label`, `tag`, `line`, `section`, `title`, `frame`, `shape` (in `read` fields) are written by the tool while the user points at the page. Keep them unchanged; never write or edit `find` yourself. If you change the `css` of such a step, remove its `find`, `label`, `tag`, `line`, `section`, `title`, `frame` and `shape`.
- `download: {css: "a.pdf", all: true, filename: "{代碼}_{檔序}_{原檔名}"}` collects every match in order. Set `empty: ok` to allow zero files.
- `read_table: {name: 月營收, row: "#monthly tbody tr", fields: {月份: {css: "td:first-child"}}}` accepts optional `frame` and `more`. Use a unique name. Alongside `output.table`, set `output.tables: [{from: 月營收, sheet: 月營收, columns: [代碼, 月份]}]` to include parent values on the detail sheet.

## Variables

Built-ins: `{原檔名}` (download filename only, without extension), `{日期}` (`YYYYMMDD`), `{時間}` (`HHMMSS`), `{日期時間}` (`YYYYMMDDHHMMSS`), `{date}`, `{time}`, `{序號}` (1-based), `{流程名}`.
Formats: `{日期:YYYY-MM}`, `{序號:3}` → `001`.
Literal braces: `{{` and `}}`.
Empty values in filenames become `無`. Extensions are preserved automatically.

## Complete Examples

### Example 1: Page table with rules, detail tab, read, download, and Excel summary

```yaml
webrelay: 1
id: k3v9q2m7x4pd
description: 每週下載 A 開頭且三個月內的課程講義
system: web
start:
  url: "https://example.com/course/101"
items:
  from: page
  row: "table#files tbody tr"
  fields:
    名稱:
      css: "td:nth-of-type(2) a"
    日期:
      css: "td:nth-of-type(3)"
      type: date
    連結:
      css: "td:nth-of-type(2) a"
      attr: href
  more:
    next: "a.next"
    max_pages: 50
  key:
    - 連結
pick:
  mode: rules
  match: all
  where:
    - field: 名稱
      op: starts_with
      value: A
    - field: 日期
      op: within
      value: 3 months
  order:
    by: 日期
    desc: true
  limit: 10
  only_new:
    retry_failed: true
each:
  - open:
      field: 連結
      then: tab
  - read:
      金額:
        css: "#total"
        clean:
          - after: "NT$"
          - digits
        type: number
  - download:
      css: "a.pdf"
      filename: "{原檔名}_{日期時間}"
      then: download
output:
  table:
    file: "課程檔案_{日期}.xlsx"
    columns:
      - 名稱
      - 日期
      - 金額
    template: null
run:
  trial: 3
  stop_after_failures: 3
  delay_ms: 0
```

### Example 2: Paste list of codes with URL template and typed Excel output

```yaml
webrelay: 1
id: b7m4r8n2w6xc
description: 依代碼清單查詢各頁欄位並彙整成 Excel
system: web
items:
  from: list
  source:
    kind: paste
  url: "https://example.com/item?code={代碼}"
  key:
    - 代碼
pick:
  mode: all
each:
  - read:
      料號:
        css: "#part-code"
      單價:
        css: "#unit-price"
        clean:
          - trim
          - after: "NT$"
        type: number
      更新日:
        css: "#updated-at"
        type: date
        format: "%d/%m/%Y"
output:
  table:
    file: "代碼查詢_{日期:YYYY-MM}.xlsx"
    columns:
      - 代碼
      - 料號
      - 單價
      - 更新日
    template: null
run:
  trial: 3
  stop_after_failures: 3
  delay_ms: 200
```

### Example 3: Infinite-scroll list with direct download and incremental history

```yaml
webrelay: 1
id: p2d9h5t3f8qk
description: 往下捲動收集全部報表連結，只下載上次之後新增的 PDF
system: web
start:
  url: "https://example.com/reports"
items:
  from: page
  row: "ul.report-list > li"
  fields:
    標題:
      css: ".title"
    檔案連結:
      css: "a.pdf-link"
      attr: href
  more:
    scroll: true
    max_items: 5000
  key:
    - 檔案連結
pick:
  mode: all
  only_new:
    retry_failed: false
each:
  - download:
      field: 檔案連結
      filename: "{序號:3}_{標題}_{日期}"
      then: download
run:
  trial: 3
  stop_after_failures: 3
  delay_ms: 100
```
