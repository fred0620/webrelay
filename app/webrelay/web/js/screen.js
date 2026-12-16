// 示範畫面：模擬 SAP／網頁，讓沒有真系統時也能練習建立與執行。
// 接上真的驅動後，Relay 覆蓋層改為透明，直接疊在真正的視窗上，這裡只畫標記（mark）。
import { h } from "./core.js";

export class Screen {
  /**
   * @param {HTMLElement} container
   * @param {(box: number[], element: object|null) => void} onPoint 使用者在畫面上指出元素
   */
  constructor(container, onPoint) {
    this.container = container;
    this.onPoint = onPoint;
    this.data = null;
    this.pointing = false;
    container.classList.add("screen");
    container.addEventListener("click", (event) => this.handleClick(event));
    new ResizeObserver(() => this.layout()).observe(container);
  }

  get scale() {
    if (!this.data) return 1;
    const [w, hgt] = this.data.size;
    return Math.min(this.container.clientWidth / w, this.container.clientHeight / hgt);
  }

  update(screen, highlight, pointing) {
    const signature = JSON.stringify([screen?.system, screen?.values, screen?.executed]);
    if (screen && signature !== this.signature) {
      this.data = screen;
      this.signature = signature;
      this.draw();
    }
    this.pointing = pointing;
    this.container.classList.toggle("pointing", pointing);
    this.drawMark(highlight);
  }

  draw() {
    const { elements, values, executed, rows, columns, title } = this.data;
    this.canvas = h("div", { class: "window" });
    for (const element of elements) {
      const [x, y, w, hgt] = element.box;
      const node = h("div", { class: `el ${element.type}`, "data-name": element.name,
        style: { left: `${x}px`, top: `${y}px`, width: `${w}px`, height: `${hgt}px` } });
      if (element.type === "field") {
        node.append(values?.[element.name] || "");
        if (x > 120) node.append(h("span", { class: "caption" }, element.label));
      } else if (element.type === "button") {
        node.append(element.label);
      } else if (element.type === "table") {
        node.append(h("div", { class: "row head" }, columns.map((c) => h("span", {}, c))));
        if (executed) rows.forEach((row) => node.append(h("div", { class: "row" }, row.map((c) => h("span", {}, c)))));
        else for (let i = 0; i < 6; i += 1) node.append(h("div", { class: "bar-ph", style: { width: `${90 - i * 9}%` } }));
      }
      this.canvas.append(node);
    }
    this.canvas.append(h("div", { class: "demo-label" }, `示範畫面：${title}`));
    this.container.replaceChildren(this.canvas);
    this.markNode = null;
    this.layout();
  }

  layout() {
    if (!this.canvas || !this.data) return;
    const [w, hgt] = this.data.size;
    const s = this.scale;
    const offsetX = (this.container.clientWidth - w * s) / 2;
    const offsetY = (this.container.clientHeight - hgt * s) / 2;
    Object.assign(this.canvas.style, { width: `${w}px`, height: `${hgt}px`, inset: "auto",
      left: `${offsetX}px`, top: `${offsetY}px`, transform: `scale(${s})`, transformOrigin: "0 0" });
  }

  drawMark(highlight) {
    if (!this.canvas) return;
    if (!highlight?.box) {
      this.markNode?.remove();
      this.markNode = null;
      return;
    }
    if (!this.markNode) {
      this.markNode = h("div", { class: "mark" }, h("span", { class: "note" }));
      this.canvas.append(this.markNode);
    }
    const [x, y, w, hgt] = highlight.box;
    this.markNode.className = `mark ${highlight.tone || ""}`;
    Object.assign(this.markNode.style, { left: `${x - 4}px`, top: `${y - 4}px`, width: `${w + 8}px`, height: `${hgt + 8}px` });
    const note = this.markNode.querySelector(".note");
    note.textContent = highlight.note || highlight.name || "";
    note.hidden = !note.textContent;
  }

  handleClick(event) {
    if (!this.pointing || !this.canvas) return;
    const target = event.target.closest(".el[data-name]");
    if (target) {
      const element = this.data.elements.find((e) => e.name === target.dataset.name);
      this.onPoint(element.box, element);
      return;
    }
    const rect = this.canvas.getBoundingClientRect();
    const s = this.scale;
    const x = (event.clientX - rect.left) / s;
    const y = (event.clientY - rect.top) / s;
    this.onPoint([x - 10, y - 10, 20, 20], null);
  }
}
