// 畫面狀態：由 SSE 事件組出來的 session（狀態、訊息、步驟、標記、toast）。
// 重新連線時伺服器會重播 snapshot，所以連上時先清空再接收；訊息依 id 合併，同 id 是更新，不會重複。

import { React } from "./h.js";
import { NEEDS_ANSWER } from "./format.js";
import { session as sessionApi } from "./api.js";

const EMPTY = {
  connected: false,
  download: null,
  session: null,      // SessionState；null＝沒有進行中的 session（顯示首頁）
  messages: [],       // 依出現順序
  steps: [],
  marks: [],
  toast: null,        // {text, tone, seq}
  ended: false,       // 收到 end 事件
  viewRequest: null,  // 引擎要求的外觀 {view, seq}
  sending: null,      // 正在送出回答的訊息 id
  drafts: {},         // 卡片上改過、引擎還沒回來的欄位 {訊息 id: {欄位: 值}}
};
const DRAFT_MS = 250;
const NO_DRAFT = {};
const timers = {};    // 每張卡片一個：{timer, sent（送出去的欄位）, seq}

let state = { ...EMPTY };
const listeners = new Set();
let seq = 0;

function set(patch) {
  state = { ...state, ...patch };
  for (const listener of listeners) listener();
}

export const store = {
  get: () => state,
  subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
  /** 連上（或重新連上）時：保留連線狀態，其他清空，等伺服器重播。 */
  reset() {
    set({ ...EMPTY, connected: true });
  },
  /** 回到首頁（session 結束後由使用者按）。 */
  clear() {
    set({ ...EMPTY, connected: state.connected });
  },
  setConnected(connected) {
    if (state.connected !== connected) set({ connected });
  },
  setSending(id) {
    set({ sending: id });
  },
  /** 卡片改了欄位：畫面先變，停一下再送給引擎；引擎重算後會用同一個 id 送回來。 */
  draft(id, patch, onError) {
    set({ drafts: { ...state.drafts, [id]: { ...state.drafts[id], ...patch } } });
    const t = (timers[id] ||= { seq: 0 });
    t.seq += 1;
    t.onError = onError;
    clearTimeout(t.timer);
    t.timer = setTimeout(() => { store.flushDraft(id); }, DRAFT_MS);
  },
  /** 立刻送出還沒送的編輯。 */
  async flushDraft(id) {
    const t = timers[id];
    const values = state.drafts[id];
    if (!t || !values) return;
    clearTimeout(t.timer);
    const { seq: at, onError } = t;
    try {
      await sessionApi.answer({ message: id, draft: true, values });
      onError?.("");
    } catch (err) {
      onError?.(err.message);
      return;
    }
    // 引擎沒有照用（例如把值改正了）：過一下就以引擎的為準
    setTimeout(() => { if (t.seq === at) dropDraft(id); }, 600);
  },
  apply(name, data) {
    switch (name) {
      case "state":
        set({ session: data && data.id ? data : null, ended: data && data.id ? state.ended : false });
        break;
      case "message":
        if (data && data.id) {
          set({ messages: mergeMessage(state.messages, data), sending: clearSending(data), drafts: settledDrafts(data) });
        }
        break;
      case "steps":
        set({ steps: Array.isArray(data) ? data : [] });
        break;
      case "marks":
        set({ marks: Array.isArray(data) ? data : [] });
        break;
      case "download":
        set({ download: data });
        setTimeout(() => {
          if (state.download === data) set({ download: null });
        }, 10000);
        break;
      case "toast":
        if (data && data.text) set({ toast: { text: data.text, tone: data.tone || "default", seq: ++seq } });
        break;
      case "view":
        if (data && data.view) set({ viewRequest: { view: data.view, seq: ++seq } });
        break;
      case "end":
        set({ ended: true, download: null, marks: [], sending: null });
        break;
      default:
        break;
    }
  },
};

function dropDraft(id) {
  if (!state.drafts[id]) return;
  const { [id]: _done, ...drafts } = state.drafts;
  set({ drafts });
}

/** 引擎送回來的卡片已經和畫面上一樣的欄位，就不用再記著。 */
function settledDrafts(message) {
  const mine = state.drafts[message.id];
  if (!mine) return state.drafts;
  const { [message.id]: _old, ...others } = state.drafts;
  if (message.answered) return others;
  const data = { ...(message.payload && message.payload.data), yaml: message.payload && message.payload.yaml };
  const left = Object.fromEntries(Object.entries(mine).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(data[k])));
  return Object.keys(left).length ? { ...others, [message.id]: left } : others;
}

export function useDraft(id) {
  return useStore().drafts[id] || NO_DRAFT;
}

function mergeMessage(list, message) {
  const index = list.findIndex((m) => m.id === message.id);
  if (index < 0) return [...list, message];
  const next = list.slice();
  next[index] = message;
  return next;
}

function clearSending(message) {
  if (!state.sending) return null;
  // 那則被回答了，或引擎回了一則新的話（例如回答不合法時的說明）：都代表這次送出已經處理完
  if (message.id === state.sending && (message.answered || message.kind === "card")) return null;   // 卡片可能換了內容繼續問
  if (message.id !== state.sending && message.role !== "user" && !state.messages.some((m) => m.id === message.id)) return null;
  return state.sending;
}

/** React hook：整份狀態（不可變物件，變了才重繪）。 */
export function useStore() {
  return React.useSyncExternalStore(store.subscribe, store.get);
}

/** 目前等回答的訊息：最後一則 answered=false 且種類需要回答的。session 結束後沒有。 */
export function pendingMessage(s) {
  if (s.ended) return null;
  // 改前面的卡片時，後面那則也還沒回答：以引擎說的為準
  const waiting = s.session && s.session.waiting && s.messages.find((m) => m.id === s.session.waiting);
  if (waiting && !waiting.answered) return waiting;
  for (let i = s.messages.length - 1; i >= 0; i -= 1) {
    const m = s.messages[i];
    if (m.role === "user") continue;
    if (!m.answered && NEEDS_ANSWER.has(m.kind)) return m;
    if (NEEDS_ANSWER.has(m.kind)) return null; // 最後一則需要回答的已經答了
  }
  return null;
}

/** 最後一則引擎說的話（覆蓋模式的對話框顯示它）。 */
export function lastRelayMessage(s) {
  for (let i = s.messages.length - 1; i >= 0; i -= 1) {
    if (s.messages[i].role !== "user") return s.messages[i];
  }
  return null;
}

/** 進度：第幾步／共幾步（不含迴圈本身那一列）、第幾列／共幾列。 */
export function progress(s) {
  const steps = s.steps.filter((st) => st.action !== "loop");
  const current = s.session && s.session.current;
  let index = steps.findIndex((st) => st.id === current);
  if (index < 0) index = steps.findIndex((st) => st.status === "running" || st.status === "waiting");
  const done = steps.filter((st) => st.status === "done" || st.status === "skipped").length;
  const total = steps.length;
  const row = s.session && s.session.row;
  const rows = s.session && s.session.rows;
  let fraction = total ? done / total : 0;
  if (rows && row && total) fraction = ((row - 1) * total + done) / (rows * total);
  return { step: index >= 0 ? index + 1 : null, total, row: row || null, rows: rows || null, fraction };
}
