import { h, useEffect, useRef, useState } from "../h.js";
import { api } from "../api.js";
import { Btn, CheckBox, Notice, SelectField } from "./ui.js";

const inspect = "/api/browser/cookies/inspect";
async function inspectFile(file) {
  if (file.size > 5 * 1024 * 1024) throw new Error("檔案不可超過 5 MB");
  const response = await fetch(inspect, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

export function LoginImport({ warning, disabled }) {
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState(null);
  const [selected, setSelected] = useState([]);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const fileInput = useRef(null);
  const mounted = useRef(false);
  const cancel = token => api.post(inspect, { cancel: true, token }).catch(() => {});
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => () => { if (preview) cancel(preview.token); }, [preview]);
  const run = async task => {
    setBusy(true);
    setError("");
    setNote("");
    try { await task(); }
    catch (err) { setError(err.message || "請重新選擇登入來源。"); }
    finally { setBusy(false); }
  };
  const choose = file => run(async () => {
    setSelected([]);
    const data = file ? await inspectFile(file) : await api.post(inspect, { source: "browser", consent: true });
    if (!mounted.current) return cancel(data.token);
    setPreview({ ...data, fromFile: !!file });
  });
  const apply = () => run(async () => {
    try {
      const result = await api.post("/api/browser/cookies/import", { token: preview.token, hosts: selected });
      const message = result.needs_login.length
        ? result.needs_login.join("、") + "：這個網站不接受帶入的登入，請在這裡登入一次。"
        : result.unverified ? "" : "已開啟網站，請確認登入狀態。";
      const pending = result.unverified ? result.unverified.join("、") + "：無法確認登入狀態，請自行檢查。" : "";
      setNote(message + pending + (preview.fromFile ? "請刪除原始登入檔案。" : ""));
    } finally { setPreview(null); }
  });
  return h("div", { className: "browser-panel" },
    h(Btn, { size: "small", disabled: busy || disabled, "aria-expanded": open,
      onClick: () => { setOpen(!open); setPreview(null); setNote(""); setError(""); } },
      open ? "收合帶入登入" : "其他…　帶入登入"),
    open && h("div", { className: "browser-panel" },
      h("p", { className: "browser-note" }, "登入資料等於你的帳號，請只匯入自己的。請先確認公司政策允許。"),
      error && h(Notice, null, error),
      note && h("p", { className: "browser-note", role: "status" }, note),
      !preview ? h("div", { className: "browser-panel" },
        h("p", { className: "browser-note" }, warning),
        h(Btn, { size: "small", disabled: busy || disabled, onClick: () => choose(null) }, "同意並從已開啟的瀏覽器選擇"),
        h("label", { htmlFor: "login-file", className: "browser-note" }, "從檔案帶入（cookies.txt 或 JSON，最多 5 MB）"),
        h(Btn, { size: "small", label: "選擇檔案", disabled: busy || disabled,
          onClick: () => fileInput.current.click() }, "選擇檔案"),
        h("div", { hidden: true },
          h("input", { id: "login-file", ref: fileInput, type: "file", accept: ".txt,.json", disabled: busy || disabled,
            onChange: e => { const file = e.target.files[0]; e.target.value = ""; if (file) choose(file); } })))
        : h("div", { className: "browser-panel" },
          h("p", { className: "browser-note" }, "請在 5 分鐘內選擇網站。只會帶入已選取的網站。"),
          preview.fromFile ? preview.hosts.map(({ host, count }, i) => h(CheckBox, {
            id: "import-" + i, key: host, label: host + "（" + count + " 筆）", checked: selected.includes(host),
            onChange: yes => setSelected(yes ? [...selected, host] : selected.filter(x => x !== host)) }))
            : h(SelectField, { id: "import-site", label: "網站", value: selected[0] || "",
              options: preview.hosts.map(x => x.host), onChange: site => setSelected(site ? [site] : []) }),
          h("div", { className: "browser-row" },
            h(Btn, { size: "small", disabled: busy, onClick: () => setPreview(null) }, "取消"),
            h(Btn, { size: "small", variant: "primary", disabled: disabled || busy || !selected.length, onClick: apply },
              busy ? "帶入中…" : "帶入登入")))));
}
