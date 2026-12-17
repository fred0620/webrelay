// 進入點：依網址 ?view= 決定外觀（無＝側邊欄、dialog＝浮動對話框、marks＝標記層），連上 SSE，
// 並處理「連按兩下 Esc（600ms 內）停止」。三種外觀共用同一份狀態（store）與同一條事件連線。

import { h, ReactDOM, useState, useEffect } from "./h.js";
import { store } from "./store.js";
import { connectEvents, session as sessionApi, shell as shellApi } from "./api.js";
import { SidebarView } from "./views/sidebar.js";
import { DialogView } from "./views/dialog.js";
import { MarksView } from "./views/marks.js";

const VIEWS = new Set(["sidebar", "dialog", "marks"]);
const ESC_WINDOW_MS = 600;

const params = new URLSearchParams(window.location.search);
const view = VIEWS.has(params.get("view")) ? params.get("view") : "sidebar";
document.documentElement.dataset.view = view;
document.body.dataset.view = view;
if (view === "dialog") document.title = "WebRelay 對話框";
if (view === "marks") document.title = "WebRelay 標記";

connectEvents({
  open: () => store.reset(),
  status: (connected) => store.setConnected(connected),
  event: (name, data) => store.apply(name, data),
});

// 連按兩下 Esc → 停止。被其他元件處理掉的 Esc（例如關大圖）不算。
let lastEsc = -Infinity;
window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.defaultPrevented || event.repeat) return;
  const now = performance.now();
  if (now - lastEsc <= ESC_WINDOW_MS) {
    lastEsc = -Infinity;
    if (store.get().session) sessionApi.stop().catch(() => {});
  } else {
    lastEsc = now;
  }
});

function App() {
  const [shell, setShell] = useState(null);
  useEffect(() => {
    if (view !== "sidebar") return;
    shellApi().then(setShell).catch(() => setShell({ available: false }));
  }, []);
  if (view === "dialog") return h(DialogView);
  if (view === "marks") return h(MarksView);
  return h(SidebarView, { shell });
}

ReactDOM.createRoot(document.getElementById("root")).render(h(App));
document.body.dataset.ready = "";
