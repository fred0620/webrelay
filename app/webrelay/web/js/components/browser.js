import { h, useEffect, useState } from "../h.js";
import { LoginImport } from "./login-import.js";
import { api } from "../api.js";
import { Btn, Notice, SelectField } from "./ui.js";

const names = { msedge: "Edge", chrome: "Chrome" };
const modes = { dedicated: "WebRelay 專用視窗", attached: "我正在開的瀏覽器" };
const options = (keys, labels) => keys.map(value => ({ value, label: labels[value] }));
export const warning = "每次連線都要在瀏覽器中允許，授權範圍涵蓋整個瀏覽器。Chrome 說明此功能供開發者使用。請遵守公司政策。";

export function BrowserPanel() {
  const [data, setData] = useState(null);
  const [choice, setChoice] = useState({});
  const [open, setOpen] = useState(false);
  const [clear, setClear] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const update = async (task) => {
    setBusy(true);
    setError("");
    try {
      const result = await task();
      setData(result);
      setChoice(result.browser);
      setClear(false);
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };
  useEffect(() => { update(() => api.get("/api/settings")); }, []);
  if (!data) return error ? h(Notice, null, error) : null;
  const attached = choice.mode === "attached";
  const change = patch => { setChoice({ ...choice, ...patch }); setClear(false); };
  const connect = () => update(async () => {
    const saved = await api.put("/api/settings", { browser: choice });
    setData(saved);
    const result = await api.post("/api/browser/connect", { consent: attached });
    setOpen(false);
    return result;
  });
  const same = data.browser.channel === choice.channel && data.browser.mode === choice.mode;
  const title = data.browser.mode === "attached" ? "已開啟的瀏覽器" : "專用視窗";
  return h("section", { className: "browser-panel", "aria-label": "瀏覽器設定" },
    h("div", { className: "browser-row" },
      h("span", { className: "browser-note" }, "瀏覽器：" + title + "（" + names[data.browser.channel] + "）"),
      h(Btn, { size: "small", variant: "ghost", disabled: busy, "aria-expanded": open,
        onClick: () => { setOpen(!open); setChoice(data.browser); setClear(false); } }, open ? "收合" : "變更")),
    data.first && data.browser.mode === "dedicated" && h("p", { className: "browser-note" },
      "這是 WebRelay 專用的視窗。第一次要登入，之後會記得。"),
    error && h(Notice, null, error),
    open && h("div", { className: "browser-panel" },
      h(SelectField, { id: "browser-mode", label: "使用方式", value: choice.mode,
        options: options(Object.keys(modes), modes), onChange: mode => change({ mode }) }),
      h(SelectField, { id: "browser-channel", label: "瀏覽器", value: choice.channel,
        options: options(data.installed, names), onChange: channel => change({ channel }) }),
      !data.installed.length && h(Notice, null, "請先安裝 Edge 或 Chrome。"),
      attached && h("p", { className: "browser-note" }, warning),
      h("div", { className: "browser-row" },
        attached && h(Btn, { size: "small", onClick: () => change({ mode: "dedicated" }) }, "改用專用視窗"),
        h(Btn, { size: "small", variant: "secondary", disabled: busy || !data.installed.includes(choice.channel),
          onClick: connect }, busy ? "處理中…" : attached ? "同意並連線" : "開啟專用視窗")),
      same && data.recent_hosts.length > 0 && h(Btn, { size: "small", disabled: busy,
        onClick: () => update(() => api.put("/api/settings", { recent_hosts: [] })) }, "清除最近網站"),
      same && !attached && !clear && h(LoginImport, { warning, disabled: busy }),
      same && !attached && (clear ? h("div", { className: "browser-panel" },
        h("p", { className: "browser-note" }, "將關閉專用視窗並刪除它的登入資料及網站設定，無法復原。"),
        h("div", { className: "browser-row" },
          h(Btn, { size: "small", disabled: busy, onClick: () => setClear(false) }, "取消"),
          h(Btn, { size: "small", variant: "danger", disabled: busy,
            onClick: () => update(() => api.post("/api/browser/clear", { confirm: true })) }, "確認清除")))
        : h(Btn, { size: "small", variant: "ghost", disabled: busy, onClick: () => setClear(true) }, "清除登入紀錄"))));
}
