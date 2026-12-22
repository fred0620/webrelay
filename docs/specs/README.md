# WebRelay specs: roadmap and shared rules

Planner and acceptance: Claude. Developer: Antigravity. Owner: the repository owner (decides scope, merges, releases).

Read order: `AGENTS.md` → this file → the spec of the version you are building. Background (Chinese): `docs/user-journeys.md`.
These files override `docs/spec.md` (v0.3 and earlier). If something is missing or impossible, **ask; do not improvise**.

## 1. Roadmap

Each version is a usable release. Do not start a version before the previous one is merged and accepted.

| Version | Spec | Outcome for the user | Gate before starting |
|---|---|---|---|
| 0.3.1 | [0.3.1.md](0.3.1.md) | Existing flows stop hanging | none |
| 0.4.0 | [0.4.0.md](0.4.0.md) | Dedicated browser window that remembers logins; pick an open tab | Owner reports `RemoteDebuggingAllowed` on the company PC |
| 0.4.2 | [0.5.0.md](0.5.0.md) §3.3, §5.4 | Repeating over items really follows each item; downloads open normally | 0.4.1 merged |
| 0.5.0 | [0.5.0.md](0.5.0.md) | Collect data from websites in batches | 0.4.0 works on the company PC |
| 0.6.0 | [0.6.0.md](0.6.0.md) | Fill web forms from Excel, including one document with many lines | Owner approves the 0.5.0 UI |
| 0.7.0 | [0.7.0.md](0.7.0.md) | The same two jobs in SAP GUI | Owner completes the SAP probe (0.7.0 §2) |
| 0.8.0 | [0.8.0.md](0.8.0.md) | Richer Excel templates; legacy builder removed | Every 0.3 flow still in use has been rebuilt |

**Backlog, no version assigned.** Do not start these without the owner's go-ahead.

| Item | Plan | Priority | Start when |
|---|---|---|---|
| WebView2 spike: web automation without remote debugging | [webview2-spike.md](webview2-spike.md) | Low, after 0.8.0 | Chrome is also blocked, IT rejects Chrome, or 0.8.0 is done |

Specs for 0.6.0 onward are complete enough to plan against, but Claude revises them after each acceptance. Re-read before starting.

## 2. The product in one paragraph

People use WebRelay only when there are **many items**. Every flow answers three questions: *which items* (a list on the page, an Excel list, or many pages with the same layout), *what to do with each* (collect or fill), and *what to hand over* (named files, an Excel file, a per-item result). Login, menus and search forms are preparation, not tasks, but flows must be able to **replay** them: once before the items, or for every item (0.5.0 §0 and §1.0).

## 3. Decisions that apply to every version

| # | Decision |
|---|---|
| D1 | **No element dictionary in new flows.** Selectors live in the flow file. Names only need to be unique inside one flow. The dictionary and its approval queue remain only for 0.3 flows until 0.8.0. |
| D2 | **One flow = one folder** (§4). Copying the folder shares the flow. |
| D3 | The tool never calls an AI service. Users copy a spec and a content-free page outline to an AI their company allows, then paste YAML back. |
| D4 | Submitting data is done by a person by default. A user may authorise automatic submission for **one run only** (0.6.0 §6). Authorisation is never stored in a flow. |
| D5 | Passwords are never read, stored, logged or turned into steps. Cookies are credentials: never logged, never exported, never placed in a flow folder. |
| D6 | Existing 0.3 flows (`workspace/flows/*.json`) keep running unchanged until 0.8.0. No automatic conversion. |
| D7 | The app stays one guided conversation in the sidebar or floating dialog. No separate main window. |
| D8 | At most **3 visible choices** per question. Everything else goes under `其他…`. |

## 4. Storage layout (introduced in 0.5.0)

```text
workspace/
  flows/
    課程檔案/                  one flow = one folder; folder name = display name
      flow.yaml
      files/                  template.xlsx, list.xlsx: inputs that belong to the flow
      previous/               last 10 versions: flow-20261219-160400.yaml
    財務/                      a folder without flow.yaml is a group, at most 2 levels deep
      各部門報表/flow.yaml
    demo-orders.json          0.3 flow, shown as 舊版
  output/                   results for the user; mirrors the groups and flows above
    課程檔案/2026-12-19_160400/
    財務/各部門報表/2026-12-19_171500/
  runs/<run id>/              run.json, items.jsonl, screenshots; keep the newest 50
  state/<flow id>/            history.jsonl: local memory, never shared
  browser/<edge|chrome>/      browser profile with logins: never shared
  settings.json
```

Rules:

- `flow.yaml` holds `id`: 12 random lowercase base32 characters, created once. State is keyed by `id`, so renaming or moving a folder loses nothing.
- The display name is the folder name; `flow.yaml` has no `name` key. The same name may exist in different groups.
- If two folders have the same `id` (the user copied a folder in Explorer), keep the `id` for the folder already recorded in `settings.json` (`known_flows: {id: relative path}`) and give the other a new `id`. If neither is recorded, the oldest `flow.yaml` keeps it. The copy starts with empty history.
- Every flow has its own output subfolder: `output/<group>/<flow name>/<YYYY-MM-DD_HHMMSS>/`. Including the group keeps flows with the same name apart. If that folder already exists, append ` (2)`. Renaming or moving a flow affects later runs only; existing results stay where they are. Deleting a flow never deletes its output.
- Paths inside `flow.yaml` are relative to the flow folder and must resolve inside it. Reject `..`, absolute paths, drive letters and links that leave the folder.
- Names: replace characters Windows forbids, reserved names (`CON`, `NUL`, …) and trailing dots or spaces; at most 60 characters. Compare names case-insensitively.
- Write atomically: temporary file in the same folder, then `os.replace`. Before overwriting, copy the current file to `previous/`.
- A broken `flow.yaml` is listed with `這個流程檔有問題` and its error list. It never hides other flows.
- Scan on start and when the home page opens, with no file watcher. Scanning 500 flows must take under 300 ms: cache by path, mtime and size.
- **Share**: `分享` creates a ZIP of `flow.yaml` and `files/` only. Show what is inside first, including the start URL and fixed values. **Import**: accept the ZIP or a folder, validate, reject path traversal, more than 200 entries or more than 100 MB unpacked, then assign a new `id`.

All paths are defined in `app/webrelay/paths.py`.

## 5. Performance budgets

Measured by the benchmark from 0.3.1 on the playground, reported in every PR. Exceeding a budget blocks the merge. Reference machine: 2 cores, Linux, headless Chrome. Windows numbers are reported separately by the owner.

| Metric | Budget |
|---|---|
| Find a known element on a 2,000-row page | 50 ms |
| Detect a repeated list and read its fields, 2,000 rows | 300 ms |
| Tool overhead per item, excluding the site | detail page 150 ms; direct fetch 30 ms; filling one field 50 ms |
| Extra wait after navigation on a page that polls forever | 500 ms |
| Python + Playwright Node CPU while idle or waiting for a click | 3% of one core |
| Python + Playwright Node memory (RSS) | 250 MB; growth during 5,000 items under 50 MB |
| UI response with a 5,000-item list | 200 ms |
| Reaction to Stop | 1 s |

General rules: never use `networkidle`; read lists with one `evaluate`, not one call per element; compute geometry only for what is drawn; send deltas over SSE, at most 5 progress events per second; stream per-item results to disk; render only visible rows above 200; import Playwright, openpyxl and COM lazily.

## 6. Working agreement

- Branch from the latest `main`. One PR per row of the spec's PR table. Keep PRs reviewable: aim for under 1,500 changed lines excluding tests and fixtures.
- `docs/contracts.md` changes first, then code. Contracts only grow.
- Every requirement gets a test. UI behaviour goes in `tests/ui/`; end-to-end tests use the playground.
- Run the full checklist in `AGENTS.md` §5. State plainly what was **not** verified, especially Windows, Edge and SAP.
- Update `docs/handoff.md` in every PR. Bump the version and `CHANGELOG.md` only in the last PR of a version.
- Text in backticks containing Chinese is exact UI copy. Other UI text: write it in Traditional Chinese following `AGENTS.md` §4.
- The repository is public: no company names, URLs, real SAP screens or real data.

PR description: what changed, how it was tested, benchmark table, what was not verified, what the owner must do, screenshots if the UI changed.
