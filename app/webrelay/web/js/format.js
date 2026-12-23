// 給人看的文字：時間格式（下午 5:30）、狀態、動作、徽章的中文名稱。
// 畫面上不顯示 ref、id、JSON，所有代號都在這裡換成白話。

/** ISO 時間 → 「下午 5:30」。不是今天時前面加「12月15日」，跨年再加年份。 */
export function clock(iso) {
  const d = parse(iso);
  if (!d) return "";
  const hour = d.getHours();
  const part = hour < 12 ? "上午" : "下午";
  const h12 = hour % 12 === 0 ? 12 : hour % 12;
  return `${part} ${h12}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function when(iso, now = new Date()) {
  const d = parse(iso);
  if (!d) return "";
  const sameDay = d.toDateString() === now.toDateString();
  if (sameDay) return `今天 ${clock(iso)}`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return `昨天 ${clock(iso)}`;
  const year = d.getFullYear() === now.getFullYear() ? "" : `${d.getFullYear()}年`;
  return `${year}${d.getMonth() + 1}月${d.getDate()}日 ${clock(iso)}`;
}

function parse(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** 標題列的狀態 Badge：[文字, tone]。 */
export function sessionBadge(state) {
  if (!state) return null;
  const building = state.kind === "build";
  switch (state.status) {
    case "waiting": return ["等你", "warning"];
    case "failed": return ["出錯", "danger"];
    case "done": return ["完成", "success"];
    case "stopped": return ["已停止", "neutral"];
    case "running": return [building ? "建立中" : "執行中", "accent"];
    default: return [building ? "建立中" : "準備中", "neutral"];
  }
}

export const STEP_STATUS = {
  pending: "待做",
  running: "進行中",
  waiting: "等你",
  done: "完成",
  failed: "失敗",
  skipped: "略過",
};

export const ACTIONS = {
  open: "開啟",
  input: "輸入",
  click: "點擊",
  key: "按鍵",
  read: "讀值",
  wait: "等待",
  manual: "人工操作",
  download: "下載",
  copy_table: "複製表格到 Excel",
  check: "檢查點",
  loop: "重複",
  special: "專屬動作",
};

export const MODES = { auto: "自動", manual: "手動", confirm: "確認後做" };

export const BADGES = {
  var: ["變數", "accent"],
  loop: ["迴圈", "neutral"],
  check: ["檢查點", "success"],
  safe: ["安全點", "neutral"],
  saves: ["會改資料", "warning"],
  manual: ["手動", "neutral"],
};

export const SYSTEMS = { web: "網頁", sap: "SAP" };

export const VALUE_KINDS = {
  fixed: "固定值",
  var: "執行前填寫",
  column: "清單欄位",
  saved: "前面讀到的值",
  item: "目前項目文字",
};

export const ROW_STATUS = {
  done: ["完成", "success"],
  skipped: ["略過", "neutral"],
  check_failed: ["檢查沒過", "danger"],
};

export const LOOP_BACKS = {
  auto: "自動（上一頁→確認→重跑）",
  back: "上一頁",
  reopen: "重開起點頁",
  replay: "重跑迴圈前步驟",
};

export const OVERFLOWS = {
  scroll: "自動捲動",
  button: "按按鈕新增列",
  none: "停下來問我",
};

export const VAR_TYPES = {
  text: "文字",
  number: "數字",
  date: "日期",
  choice: "下拉選單",
};

export const ELEMENT_KINDS = {
  field: "欄位", button: "按鈕", table: "表格", tab: "分頁", menu: "選單", link: "連結", text: "文字", other: "其他",
};

export const CUE_LABELS = {
  id: "代號", label: "標籤", type: "類型", role: "角色", text: "文字", css: "選擇器", near: "相對位置",
};

const SIDES = { right: "右邊", left: "左邊", below: "下面", above: "上面" };

/** 線索的值轉成一行字（near 是物件）。 */
export function cueText(key, value) {
  if (value == null || value === "") return "";
  if (key === "near" && typeof value === "object") return `「${value.label || ""}」的${SIDES[value.side] || "旁邊"}`;
  return String(value);
}

export const LAST_RUN = { done: ["完成", "success"], failed: ["出錯", "danger"], stopped: ["已停止", "neutral"], running: ["執行中", "accent"] };

/** 回答訊息的種類：這些種類在 answered=false 時需要使用者回答。 */
export const NEEDS_ANSWER = new Set(["choices", "multi", "text", "form", "point", "confirm", "error", "card"]);
