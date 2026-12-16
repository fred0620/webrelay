// 對話流：側邊欄與覆蓋層共用。新訊息附加在後面；只有目前等待中的問題可以回答。
import { h } from "./core.js";

export class Chat {
  /**
   * @param {HTMLElement} container
   * @param {(body: {value: string, label: string}) => void} onReply
   */
  constructor(container, onReply) {
    this.container = container;
    this.onReply = onReply;
    this.nodes = new Map();
    this.messages = [];
    this.waitingSeq = null;
  }

  get lastSeq() {
    return this.messages.length ? this.messages[this.messages.length - 1].seq : 0;
  }

  get waiting() {
    return this.messages.find((m) => m.seq === this.waitingSeq) || null;
  }

  update(state) {
    for (const message of state.messages || []) {
      if (this.nodes.has(message.seq)) continue;
      this.messages.push(message);
      const node = this.render(message);
      this.nodes.set(message.seq, node);
      this.container.append(node);
    }
    this.waitingSeq = state.waiting_seq ?? null;
    for (const [seq, node] of this.nodes) {
      const active = seq === this.waitingSeq;
      node.classList.toggle("active", active);
      node.querySelectorAll("button, input").forEach((control) => { control.disabled = !active; });
      node.querySelector(".waiting-hint")?.toggleAttribute("hidden", !active);
    }
    if (state.messages?.length) this.container.scrollTop = this.container.scrollHeight;
    const input = this.container.querySelector(".msg.active input");
    if (input && document.activeElement?.tagName !== "INPUT") input.focus();
  }

  render(message) {
    const tone = message.tone === "human" ? "human" : message.kind;
    const bubble = h("div", { class: "bubble" }, message.text);
    if (message.detail) {
      bubble.append(h("div", { class: "detail" },
        Object.entries(message.detail).flatMap(([key, value]) => [h("span", {}, key), h("span", {}, value)])));
    }
    if (message.kind === "check") {
      bubble.append(h("div", { class: "check" },
        Object.entries(message.data || {}).map(([key, value]) =>
          h("div", {}, h("div", { class: "help" }, key), h("div", { class: "value" }, value))),
        h("span", { class: `tag ${message.ok ? "ok" : "bad"}` },
          message.ok ? "符合規則" : "不符規則", " ", Object.entries(message.rule || {}).map(([k, v]) => `${k} ${v}`).join("、"))));
    }
    if (message.choices) {
      bubble.append(h("div", { class: "choices" }, message.choices.map((choice, index) =>
        h("button", {
          class: `btn ${index === 0 ? (tone === "human" ? "human" : "primary") : ""}`,
          type: "button",
          onclick: () => this.onReply({ value: choice.value, label: choice.label }),
        }, choice.label))));
    }
    if (message.kind === "input") {
      const field = h("input", { type: "text", placeholder: message.placeholder || "", maxlength: "200", "aria-label": message.text });
      const send = () => { if (field.value.trim()) this.onReply({ value: field.value.trim(), label: field.value.trim() }); };
      field.addEventListener("keydown", (event) => { if (event.key === "Enter") send(); });
      bubble.append(h("div", { class: "answer" }, field, h("button", { class: "btn primary", type: "button", onclick: send }, "送出")));
    }
    if (message.kind === "point") {
      bubble.append(h("div", { class: "waiting-hint" }, "在畫面上點一下要指的元素。"));
    }
    return h("div", { class: `msg ${message.role} ${tone}`, "data-seq": message.seq, "data-kind": message.kind }, bubble);
  }
}
