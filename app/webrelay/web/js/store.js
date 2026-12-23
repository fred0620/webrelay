// 畫面狀態：由 SSE 事件組出來的 session（狀態、訊息、步驟、標記、toast）。
// 重新連線時伺服器會重播 snapshot，所以連上時先清空再接收；訊息依 id 合併，同 id 是更新，不會重複。

import { React } from "./h.js";
import { NEEDS_ANSWER } from "./format.js";
import { clientId, session as sessionApi } from "./api.js";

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
  sendingRev: 0,      // 那次送出的編號
  // 卡片上改過、引擎還沒處理到的欄位 {訊息 id: {values: {欄位: 值}, revs: {欄位: 編號}, error}}
  drafts: {},
};
// 每次編輯與送出都有一個遞增的編號。引擎在 payload.seen[clientId] 說它處理到幾號，
// 在那之前畫面以使用者打的為準；引擎慢、斷線重連都不會吃掉打到一半的字。
const DRAFT_MS = 250;
const NO_DRAFT = {};
const sync = {};      // 每張卡片一個：{timer, sent（引擎收下的編號）, busy（送出中的請求）, composing（注音組字中）}
let rev = 0;
let draftsOf = null;  // 這些編輯屬於哪一個 session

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
    set({ ...EMPTY, connected: true, drafts: state.drafts });       // 沒送成功的編輯留著，收到同一個 session 後再送
  },
  /** 回到首頁（session 結束後由使用者按）。 */
  clear() {
    forgetDrafts();
    set({ ...EMPTY, connected: state.connected });
  },
  setConnected(connected) {
    if (state.connected !== connected) set({ connected });
  },
  setSending(id, at = 0) {
    set({ sending: id, sendingRev: at });
  },
  /** 這次編輯或送出的編號，跟著請求一起送。 */
  nextRev() {
    rev += 1;
    return { id: clientId, n: rev };
  },
  /** 卡片改了欄位：畫面先變，停一下再送給引擎；引擎重算後會用同一個 id 送回來。 */
  draft(id, patch) {
    const { n } = store.nextRev();
    const old = state.drafts[id] || { values: {}, revs: {} };
    const revs = Object.fromEntries(Object.keys(patch).map((k) => [k, n]));
    draftsOf = state.session && state.session.id;
    set({ drafts: { ...state.drafts, [id]: { values: { ...old.values, ...patch }, revs: { ...old.revs, ...revs }, error: "" } } });
    schedule(id);
  },
  /** 立刻送出還沒送的編輯。回傳引擎是不是都收下了。 */
  async flushDraft(id) {
    const t = syncOf(id);
    clearTimeout(t.timer);
    while (t.busy) await t.busy;                    // 一次只送一個，順序才不會顛倒
    const mine = state.drafts[id];
    if (!mine) return true;
    const keys = Object.keys(mine.values).filter((k) => mine.revs[k] > t.sent);
    if (!keys.length) return true;
    const n = Math.max(...keys.map((k) => mine.revs[k]));
    const body = { message: id, draft: true, rev: { id: clientId, n }, values: Object.fromEntries(keys.map((k) => [k, mine.values[k]])) };
    const send = sessionApi.answer(body).then(() => "", (err) => err.message || "沒有送出去，請再試一次");
    t.busy = send;
    const error = await send;
    t.busy = null;
    if (!error) t.sent = Math.max(t.sent, n);
    if (state.drafts[id] && state.drafts[id].error !== error) {
      set({ drafts: { ...state.drafts, [id]: { ...state.drafts[id], error } } });
    }
    return !error;
  },
  /** 全部送出：打開別張卡片之前用。 */
  async flushAll() {
    const done = await Promise.all(Object.keys(state.drafts).map((id) => store.flushDraft(id)));
    return done.every(Boolean);
  },
  /** 注音、拼音還在組字時不送，選好字再送。 */
  composing(id, on) {
    syncOf(id).composing = on;
    if (!on && state.drafts[id]) schedule(id);
  },
  /** 離開欄位：引擎改正過的值（例如去掉空白）這時才換上去。 */
  settle(id) {
    const message = state.messages.find((m) => m.id === id);
    if (message) set({ drafts: settledDrafts(message, true) });
  },
  apply(name, data) {
    switch (name) {
      case "state":
        if (data && data.id && draftsOf && draftsOf !== data.id) forgetDrafts();      // 換了一個 session，訊息 id 會重複
        set({ session: data && data.id ? data : null, ended: data && data.id ? state.ended : false });
        if (data && data.id) Object.keys(state.drafts).forEach((id) => { if (state.drafts[id].error) schedule(id); });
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
        forgetDrafts();
        set({ ended: true, download: null, marks: [], sending: null });
        break;
      default:
        break;
    }
  },
};

function syncOf(id) {
  return (sync[id] ||= { timer: null, sent: 0, busy: null, composing: false });
}

function schedule(id) {
  const t = syncOf(id);
  clearTimeout(t.timer);
  t.timer = setTimeout(() => { if (!t.composing) store.flushDraft(id); }, DRAFT_MS);
}

function forgetDrafts() {
  for (const id of Object.keys(sync)) {
    clearTimeout(sync[id].timer);
    delete sync[id];
  }
  draftsOf = null;
  if (Object.keys(state.drafts).length) set({ drafts: {} });
}

const seenBy = (message) => (message.payload && message.payload.seen && message.payload.seen[clientId]) || 0;

function typingIn(id) {
  const el = document.activeElement;
  return !!el && el.matches("input:not([type=checkbox]), textarea") && !!el.closest(`[data-message="${CSS.escape(id)}"]`);
}

/** 引擎已經處理到的欄位就不用再記著。引擎改正了值、而使用者還在打字時先不換，離開欄位再換。 */
function settledDrafts(message, left = false) {
  const mine = state.drafts[message.id];
  if (!mine) return state.drafts;
  const { [message.id]: _old, ...others } = state.drafts;
  if (message.answered) return others;
  const seen = seenBy(message);
  const data = { ...(message.payload && message.payload.data), yaml: message.payload && message.payload.yaml };
  const typing = !left && typingIn(message.id);
  const keep = Object.keys(mine.values).filter((k) => mine.revs[k] > seen
    || (typing && JSON.stringify(mine.values[k]) !== JSON.stringify(data[k])));
  if (!keep.length) return others;
  const only = (from) => Object.fromEntries(keep.map((k) => [k, from[k]]));
  return { ...others, [message.id]: { ...mine, values: only(mine.values), revs: only(mine.revs) } };
}

/** {values, error}：這張卡片還沒處理完的編輯。 */
export function useDraft(id) {
  const mine = useStore().drafts[id];
  return { values: mine ? mine.values : NO_DRAFT, error: mine ? mine.error : "" };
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
  if (message.id === state.sending && message.answered) return null;
  // 卡片可能換了內容繼續問：看引擎是不是處理到這次送出，編輯的回音不算
  if (message.id === state.sending && message.kind === "card" && state.sendingRev && seenBy(message) >= state.sendingRev) return null;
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
  // 卡片可以回頭改，還沒回答的可能不只一則：只認引擎說的那一則，沒說就是正在做
  if (s.session && s.session.guide === "collect") {
    const waiting = s.messages.find((m) => m.id === s.session.waiting);
    return waiting && !waiting.answered ? waiting : null;
  }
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
