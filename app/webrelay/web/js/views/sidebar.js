// 側邊欄 app（沒有 ?view=）：標題列（流程名、狀態、外觀切換、展開、停止）、分頁、內容、底部回答區。
// 沒有 session 時是首頁（流程、字典）；按「執行」先出現執行前表單。
// 覆蓋模式由外殼開另外兩個視窗；沒有外殼（一般瀏覽器）時改在側邊欄上方顯示對話框樣式的卡片，不畫標記。

import { h, S, useState, useEffect, useLayoutEffect, useRef, cx } from "../h.js";
import { useStore, store, pendingMessage } from "../store.js";
import { sessionBadge } from "../format.js";
import { session as sessionApi, flows as flowsApi } from "../api.js";
import { Btn, Badge, TabBar, Notice, useStickToBottom } from "../components/ui.js";
import { Download, MessageList } from "../components/message.js";
import { AnswerArea } from "../components/answer.js";
import { LevelBar } from "../components/cards.js";
import { StepsPanel } from "../components/steps.js";
import { FlowChart, chartFromSteps } from "../components/chart.js";
import { DictionaryPanel } from "../components/dictionary.js";
import { HomePanel } from "../components/home.js";
import { RunForm } from "../components/runform.js";
import { FlowEditor } from "../components/editor.js";
import { DialogPanel } from "./dialog.js";
import { ScreenToast } from "./marks.js";

export function SidebarView({ shell }) {
  const s = useStore();
  const [wide, setWide] = useState(false);
  const [error, setError] = useState("");
  const lastRequest = useRef(null);

  // 引擎要求切換外觀（例如出錯時切回側邊欄）：轉給外殼，真正的視窗切換由外殼做。
  useEffect(() => {
    const req = s.viewRequest;
    if (!req || lastRequest.current === req.seq) return;
    lastRequest.current = req.seq;
    if (s.session && s.session.view !== req.view) sessionApi.view(req.view).catch(() => {});
  }, [s.viewRequest]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { document.body.classList.toggle("is-wide", wide); }, [wide]);

  const active = !!s.session;
  const overlayFallback = active && !s.ended && s.session.view === "overlay" && !(shell && shell.available);

  return h("div", { className: cx("sidebar", wide && "sidebar--wide") },
    h(Header, { s, wide, setWide, setError }),
    error ? h("div", { className: "sidebar__notice" }, h(Notice, null, error)) : null,
    !s.connected && !active ? h("div", { className: "sidebar__notice" }, h(Notice, { tone: "neutral" }, "正在連線到工具…")) : null,
    s.download && !overlayFallback ? h("div", { className: "sidebar__notice" }, h(Download, { file: s.download })) : null,
    active ? h(SessionBody, { s, wide }) : h(HomeBody, null),
    overlayFallback ? h("div", { className: "overlay-card", role: "region", "aria-label": "覆蓋模式對話框" },
      h(DialogPanel, { s, live: false, note: "這台電腦沒有桌面外殼，所以不會在畫面上畫框；切回側邊欄可以看完整對話。" })) : null,
    active ? null : h("div", { className: "toast-anchor" }, h(ScreenToast, { toast: s.toast, className: "sidebar-toast" })));
}

function Header({ s, wide, setWide, setError }) {
  const st = s.session;
  const badge = sessionBadge(st);
  const toggleView = async () => {
    setError("");
    try {
      await sessionApi.view(st.view === "overlay" ? "sidebar" : "overlay");
    } catch (err) {
      setError(err.message);
    }
  };
  const stop = async () => {
    setError("");
    try {
      await sessionApi.stop();
    } catch (err) {
      setError(err.message);
    }
  };
  const title = st ? st.flow_name || (st.kind === "build" ? "建立新流程" : "流程") : "WebRelay";
  return h("header", { className: "bar" },
    h("div", { className: "bar__title" },
      st ? h("span", { className: "bar__app" }, "WebRelay") : null,
      h("div", { className: "bar__line" },
        h("h1", { className: "bar__flow", title }, title),
        badge && !s.ended ? h(Badge, { tone: badge[1], dot: true }, badge[0]) : null,
        s.ended && st ? h(Badge, { tone: st.status === "done" ? "success" : "neutral", dot: true }, st.status === "done" ? "完成" : "已結束") : null)),
    h("div", { className: "bar__tools" },
      st && !s.ended ? h(Btn, {
        variant: "ghost", icon: st.view === "overlay" ? "sidebar" : "overlay",
        label: st.view === "overlay" ? "切回側邊欄" : "切換成覆蓋模式", onClick: toggleView,
      }) : null,
      h(Btn, { variant: "ghost", icon: wide ? "collapse" : "expand", label: wide ? "收回寬版" : "展開寬版", "aria-pressed": wide, onClick: () => {
        setWide(!wide);
        sessionApi.width(wide ? 400 : 720).catch(() => {}); // 外殼調整視窗寬度；失敗不影響畫面
      } }),
      st && !s.ended ? h(Btn, { size: "small", icon: "stop", onClick: stop, className: "stop-btn", "aria-label": "停止（連按兩下 Esc 也可以）" }, "停止") : null));
}

function HomeBody() {
  const [tab, setTab] = useState("flows");
  const [runFlow, setRunFlow] = useState(null);
  const [editFlow, setEditFlow] = useState(null);
  return h("div", { className: "sidebar__main" },
    h("nav", { className: "sidebar__tabs" },
      h(TabBar, { label: "首頁分頁", value: tab, onChange: setTab, tabs: [{ value: "flows", label: "流程" }, { value: "dict", label: "字典" }] })),
    h("div", { className: "sidebar__content", id: "tabpanel", role: "tabpanel", "aria-labelledby": `tab-${tab}` },
      tab === "dict" ? h(DictionaryPanel, null)
        : runFlow ? h(RunForm, { flow: runFlow, onBack: () => setRunFlow(null) })
          : editFlow ? h(FlowEditor, { flow: editFlow, onBack: () => setEditFlow(null) })
            : h(HomePanel, { onRun: setRunFlow, onEdit: setEditFlow })));
}

function SessionBody({ s, wide }) {
  const [tab, setTab] = useState("chat");
  const pending = pendingMessage(s);
  const errorMessage = pending && pending.kind === "error" ? pending : null;
  const showChatSide = wide && tab !== "chat";
  const tabs = [
    { value: "chat", label: "對話" },
    { value: "steps", label: "步驟", count: s.steps.length || null },
    { value: "chart", label: "流程圖" },
    { value: "dict", label: "字典" },
  ];
  const guide = s.session.guide === "collect";     // 新的建立引導只有對話：步驟與規則都在卡片裡
  return h("div", { className: cx("sidebar__main", guide && "sidebar__main--guide") },
    guide ? null : h("nav", { className: "sidebar__tabs" }, h(TabBar, { label: "分頁", value: tab, onChange: setTab, tabs })),
    h("div", { className: cx("sidebar__panes", showChatSide && "sidebar__panes--split") },
      tab !== "chat" ? h("div", { className: "sidebar__content", id: "tabpanel", role: "tabpanel", "aria-labelledby": `tab-${tab}` },
        tab === "steps" ? h(StepsPanel, { steps: s.steps, errorMessage, sending: s.sending })
          : tab === "chart" ? h(ChartTab, { s })
            : h(DictionaryPanel, null)) : null,
      tab === "chat" || showChatSide ? h(ChatPane, { s, pending, onPickStep: () => setTab("steps"), labelled: tab === "chat" }) : null));
}

/** 元素在捲動容器內容裡的位置。換題時泡泡會滑動，getBoundingClientRect 量到的是滑到一半的位置，所以不用它。 */
function topIn(box, node) {
  let top = 0;
  for (let at = node; at && at !== box; at = at.offsetParent) top += at.offsetTop;
  return top;
}

function ChatPane({ s, pending, onPickStep, labelled }) {
  const scroller = useRef(null);
  const card = pending && pending.kind === "card";
  const last = s.messages[s.messages.length - 1];
  // 後面沒有別的卡片：是最新的一題，不是回頭改前面的
  const atEnd = card && !s.messages.slice(s.messages.indexOf(pending) + 1).some((m) => m.kind === "card");
  // 卡片在編輯時會一直更新，不能每次都捲到底：有新的一則才捲。回頭改前面的卡片時，捲到那張的開頭，之後有新訊息也留在那裡
  useStickToBottom(scroller, card ? [atEnd ? s.messages.length : 0, pending.id] : [s.messages.length, last, pending && pending.id]);
  useLayoutEffect(() => {
    const box = scroller.current;
    const node = card && box && box.querySelector(".c-card");
    if (!node) return undefined;
    const aim = () => {
      const top = !atEnd || node.offsetHeight > box.clientHeight - 32;
      box.scrollTop = top ? topIn(box, node) - 16 : box.scrollHeight;
    };
    aim();
    // 換題後約半秒，每一列會滑到新位置（整段高度不變，觀察大小抓不到）：這段時間每一格都重新對準，使用者自己動手就停
    const until = performance.now() + 900;
    let frame = requestAnimationFrame(function again() {
      aim();
      if (performance.now() < until) frame = requestAnimationFrame(again);
    });
    const stop = () => cancelAnimationFrame(frame);
    // 只有真的要自己看別處才停：在對話裡捲動、點、打字，或按會捲動、移動焦點的鍵。連點兩下「下一步」不算
    const keys = (event) => {
      if (event.target.closest(".c-card input, .c-card textarea, .c-card select")
        || /^(Arrow|Page|Home$|End$|Tab$)/.test(event.key) || (event.key === " " && !event.target.closest(".answer-bar"))) stop();
    };
    const hands = ["wheel", "pointerdown", "touchstart"];
    hands.forEach((name) => box.addEventListener(name, stop, { passive: true }));
    window.addEventListener("keydown", keys, true);
    return () => {
      stop();
      hands.forEach((name) => box.removeEventListener(name, stop));
      window.removeEventListener("keydown", keys, true);
    };
  }, [card && pending.id]); // eslint-disable-line react-hooks/exhaustive-deps
  return h("div", { className: "chat-pane" },
    h(LevelBar, { level: pending && pending.payload && pending.payload.level }),
    h("div", {
      className: "sidebar__content chat-scroll", ref: scroller, id: labelled ? "tabpanel" : undefined,
      role: labelled ? "tabpanel" : "region", "aria-labelledby": labelled ? "tab-chat" : undefined, "aria-label": labelled ? undefined : "對話",
    },
      h("div", { className: "chat-log", "aria-live": "polite", "aria-relevant": "additions text" },
        s.messages.length ? h(MessageList, {
          messages: s.messages, pendingId: pending && pending.id,
          liveId: !s.ended && s.session && s.session.status === "running" ? (s.messages[s.messages.length - 1] || {}).id : null,
        })
          : h("p", { className: "empty__text" }, "等工具開始…")),
      card ? h("p", { className: "sr-only", role: "status" }, pending.payload && pending.payload.summary) : null),
    h("div", { className: "toast-anchor" }, h(ScreenToast, { toast: s.toast, className: "sidebar-toast" })),
    h(Footer, { s, pending, onPickStep }));
}

function Footer({ s, pending, onPickStep }) {
  if (s.ended) {
    return h("footer", { className: "answer-bar" },
      h("div", { className: "answer-end" },
        h("span", { className: "answer-end__text" }, s.session && s.session.status === "done" ? "這次的工作完成了。" : "這次的工作已經結束。"),
        h(Btn, { variant: "primary", icon: "home", onClick: () => store.clear() }, "回到流程清單")));
  }
  if (!pending) {
    return h("footer", { className: "answer-bar answer-bar--idle" },
      h("span", { className: "answer-idle" }, h(S.Spinner, { size: 12 }), "工具正在做，不用回答"));
  }
  return h("footer", { className: "answer-bar" },
    h(AnswerArea, { message: pending, sending: s.sending, onPickStep }));
}

function ChartTab({ s }) {
  const flowId = s.session && s.session.flow;
  const building = s.session && s.session.kind === "build";
  const [chart, setChart] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!flowId || building) return undefined;
    let alive = true;
    flowsApi.get(flowId).then((d) => { if (alive) setChart(d.chart || { nodes: [] }); })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [flowId, building]);
  const statusById = Object.fromEntries(s.steps.map((st) => [st.id, st.status]));
  const useSteps = building || !flowId;
  return h(FlowChart, {
    chart: useSteps ? chartFromSteps(s.steps) : chart, statusById: building ? {} : statusById,
    loading: !useSteps && !chart && !error, error: useSteps ? "" : error,
  });
}
