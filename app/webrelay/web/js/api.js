// 和本機服務溝通：HTTP API（contracts.md 第 6 節）與 SSE 事件連線（第 5 節）。
// 事件連線同時是「頁面還開著」的保持連線；頁面關閉時用 sendBeacon 通知 /api/bye。

export const clientId = makeClientId();

function makeClientId() {
  const bytes = new Uint8Array(9);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** 錯誤訊息一律是給人看的話；伺服器回 {"error": "..."} 時直接用它。 */
export class ApiError extends Error {
  constructor(message, status, problems = null) {
    super(message);
    this.status = status;
    this.problems = Array.isArray(problems) ? problems : [];
  }
}

async function request(method, path, body) {
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (_error) {
    throw new ApiError("連不上工具，請確認 WebRelay 還開著", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError((data && data.error) || "請求無法處理，請再試一次", response.status, data && data.problems);
  }
  return data;
}

export const api = {
  get: (path) => request("GET", path),
  post: (path, body = {}) => request("POST", path, body),
  put: (path, body = {}) => request("PUT", path, body),
  del: (path) => request("DELETE", path),
};

const enc = encodeURIComponent;

export const flows = {
  list: () => api.get("/api/flows"),
  get: (id) => api.get(`/api/flows/${enc(id)}`),
  save: (id, flow) => api.put(`/api/flows/${enc(id)}`, flow),
  parse: (id, text) => api.post(`/api/flows/${enc(id)}/parse`, { text }),
};

export const flows2 = {
  openOutput: (id) => api.post(`/api/flows2/${enc(id)}/output/open`),
  get: (id) => api.get(`/api/flows2/${enc(id)}`),
  save: (id, body) => api.put(`/api/flows2/${enc(id)}`, body),
  del: (id) => api.del(`/api/flows2/${enc(id)}`),
  check: (yaml) => api.post("/api/flows/check", { yaml }),
  preview: (body) => api.post("/api/preview", body),
  share: (id, preview = true) => api.post(`/api/flows2/${enc(id)}/share`, { preview }),
  clearHistory: (id) => api.post(`/api/flows2/${enc(id)}/history/clear`, { confirm: true }),
};

export const tabs = () => api.get("/api/tabs");

export const dictionary = {
  get: () => api.get("/api/dictionary"),
  decide: (id, approve) => api.post(`/api/dictionary/pending/${enc(id)}`, { approve }),
};

export const session = {
  build: (flow, step) => api.post("/api/session",
    flow ? (step ? { kind: "build", flow, step } : { kind: "build", flow }) : { kind: "build" }),
  run: (flow, rows, mode) => api.post("/api/session", { kind: "run", flow, rows, mode }),
  answer: (answer) => api.post("/api/session/answer", answer),
  stop: () => api.post("/api/session/control", { action: "stop" }),
  view: (view) => api.post("/api/session/control", { action: "view", view }),
  /** 側邊欄寬度（外殼的 set_sidebar_width）：展開 720、收合 400。 */
  width: (width) => api.post("/api/session/control", { action: "width", width }),
};

export const shell = () => api.get("/api/shell");
export const openOutput = () => api.post("/api/output/open");

const EVENTS = ["state", "message", "steps", "marks", "toast", "view", "end"];

/**
 * 連上 SSE。handlers.open() 在每次（重新）連上時先呼叫，讓畫面清空後接收伺服器重播的 snapshot；
 * handlers.event(name, data) 處理每個事件；handlers.status(connected) 回報連線狀態。
 * EventSource 斷線會自己重連。
 */
export function connectEvents(handlers) {
  const source = new EventSource(`/api/session/events?client=${enc(clientId)}`);
  source.addEventListener("open", () => {
    handlers.open?.();
    handlers.status?.(true);
  });
  source.addEventListener("error", () => handlers.status?.(source.readyState === EventSource.OPEN));
  for (const name of EVENTS) {
    source.addEventListener(name, (event) => {
      let data = null;
      try {
        data = event.data ? JSON.parse(event.data) : {};
      } catch (_error) {
        return; // 格式不對的事件略過，不讓整頁壞掉
      }
      handlers.event(name, data);
    });
  }
  window.addEventListener("pagehide", () => {
    source.close();
    navigator.sendBeacon(`/api/bye?client=${enc(clientId)}`);
  });
  return source;
}
