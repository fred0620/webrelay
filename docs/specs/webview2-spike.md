# WebView2 spike: web automation without remote debugging

Status: **backlog, low priority.** Planned 2026-12-22. Not a release and not approved for development. It must not delay 0.5.0 to 0.8.0.

## 1. Why

WebRelay drives Chrome or Edge from outside through Playwright, which needs remote debugging. An organisation can forbid that per browser (`RemoteDebuggingAllowed=false`). The owner's company PC forbids it for Edge and leaves it unset for Chrome, so Chrome is the default and works today. If Chrome is locked down too, WebRelay loses all web flows.

WebView2 embeds the page in a window WebRelay owns. The host runs scripts and calls DevTools methods inside its own process, with no debugging port or pipe. Microsoft documents that Edge browser policies do not apply to WebView2 by design: <https://learn.microsoft.com/microsoft-edge/webview2/concepts/enterprise>. **Technically possible is not the same as allowed:** §3 comes first.

## 2. When to start

Start after 0.8.0, or earlier if one of these happens:

1. Chrome on a company PC reports `RemoteDebuggingAllowed=false`, or stops working for the same reason.
2. IT says the tool may not control Chrome, but may use WebView2.
3. Colleagues who should use WebRelay cannot have Chrome.

## 3. Gate: ask IT first

The owner asks, and records the answer without names or internal addresses:

- May an internal tool open company sites in its own WebView2 window, fill forms and download files when the user starts it?
- Is controlling Chrome acceptable instead?
- May that window use Windows single sign-on and keep a login between runs?

If the answer to the first question is no, stop. Do not look for another way around it.

## 4. Scope

A standalone script in `scripts/`, run by hand on Windows. It does not change `app/`, the flow format or the UI. Reuse the installed `pywebview` and `pythonnet`; add no dependency.

Out of scope: replacing the driver, UI design, SAP, macOS and Linux, taking over tabs already open in Chrome or Edge.

Never do these, because they recreate or evade the restricted mechanism:

- start WebView2 with `--remote-debugging-port` or `--remote-debugging-pipe`, or connect Playwright or Selenium to it;
- change policy keys, or ship a separate browser to avoid them.

## 5. Tests

Use the playground first. Use a real company site only for test 1, read-only, after §3 is approved. Run each test 5 times.

| # | Question | How | Pass |
|---|---|---|---|
| 1 | Does company sign-in work? | Open a site that uses SSO, with `AllowSingleSignOnUsingOSPrimaryAccount` on. Close and reopen the script with the same user data folder | Signed in without an error; after reopening, no more prompts than Chrome shows |
| 2 | Can it click and type like a person? | Run `_web_scan.js` through `ExecuteScriptAsync`; click and type with in-process `Input.*` DevTools calls. Pages 01, 09, 22 | Correct element every time; the page receives trusted events; the right values are saved |
| 3 | Do iframes work? | Page 07, plus one cross-origin iframe served from a second local port | Scan, click and read inside both |
| 4 | Do new windows work? | `NewWindowRequested`: page 13, a `window.open` login popup, a `noopener` link | Opens in a window we control, opener and login kept, returns to the list after closing |
| 5 | Do downloads work? | `DownloadStarting`: page 21, two files with the same name, one slow file | Chosen folder and name, no overwrite, completion and failure both detected |

Also record, without a pass mark: Python memory and CPU with one page open, time to scan 2,000 rows (page 12), and whether a slow page freezes the sidebar.

The report prints only test number, pass or fail, timing, Windows and WebView2 versions, and error type. No addresses, page text, account names or file names.

## 6. Decision

| Result | Next |
|---|---|
| All 5 pass | Write a full spec: a second web driver behind the existing `contracts.driver.Driver`. Keep Chrome for users who need tabs already open |
| Test 1 fails | Stop. Without company sign-in the rest has no value |
| Only 3, 4 or 5 fail | Owner decides whether the missing feature is acceptable |
| Test 2 fails | Stop, and re-evaluate a browser extension, which needs IT to approve it and its native messaging host |

## 7. Known costs if it goes ahead

- `web.py`, `web_collect.py` and `browser.py` (about 2,900 lines) call Playwright directly. Waiting, frames, popups and downloads need a replacement. The scan and collect JavaScript should mostly carry over; the spike checks this only for `_web_scan.js`.
- Users sign in again inside the WebRelay window. Tabs already open elsewhere cannot be used.
- It is a new visible window. Decision D7 (no separate main window) needs the owner's agreement: this window would show the website only, and the conversation stays in the sidebar.
- Tests need Windows. The current Linux suite cannot cover it.

## 8. Work split

1. Owner: §3.
2. Claude: write the script and step-by-step instructions in Traditional Chinese.
3. Owner: run it on the company PC and return the report.
4. Claude: write the decision as an ADR.
