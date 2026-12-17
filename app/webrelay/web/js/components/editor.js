// 流程圖編輯器（從首頁「修改」進入，沒有進行中的 session）：
// - 左／上區：可編輯流程圖（點選節點、拖曳或上下移動排序、移進／移出迴圈、刪除迴圈保留子步驟）
// - 下區：選中步驟的設定面板（標題、手動/自動/確認、安全點、會改資料、值來源、表格逐列、迴圈設定、進階設定 args、重新指定）
// - 「變數」分頁：管理流程變數，改名時同步更新所有引用；「儲存」送 PUT /api/flows/<id>，「復原」回到載入版本。

import { h, useState, useEffect, useRef } from "../h.js";
import { flows as flowsApi, dictionary as dictApi, session as sessionApi } from "../api.js";
import {
  ACTIONS, MODES, VALUE_KINDS, LOOP_BACKS, OVERFLOWS, VAR_TYPES, CUE_LABELS,
} from "../format.js";
import { Btn, TextField, SelectField, CheckBox, Seg, Notice } from "./ui.js";
import { Icon, SystemIcon } from "./icon.js";
import { StepBadges } from "./steps.js";

const ELEMENT_ACTIONS = new Set(["input", "click", "read", "download", "copy_table", "wait", "special"]);
const CUE_KEYS = ["id", "label", "role", "type", "text", "css", "near"];

function clone(obj) {
  return JSON.parse(JSON.stringify(obj));
}

function normalize(obj) {
  if (Array.isArray(obj)) return obj.map(normalize);
  if (obj && typeof obj === "object") {
    const out = {};
    for (const k of Object.keys(obj).sort()) {
      const v = obj[k];
      if (v === undefined || v === null || v === "") continue;
      if (Array.isArray(v) && v.length === 0) continue;
      if (typeof v === "object" && !Array.isArray(v) && Object.keys(normalize(v)).length === 0) continue;
      out[k] = normalize(v);
    }
    return out;
  }
  return obj;
}

function cleanStepForSave(step) {
  const s = clone(step);
  if (s.args) {
    const nextArgs = {};
    for (const [k, v] of Object.entries(s.args)) {
      if (v === "" || v === undefined || v === null) continue;
      if (Array.isArray(v) && v.length === 0) continue;
      nextArgs[k] = v;
    }
    if (Object.keys(nextArgs).length) s.args = nextArgs;
    else delete s.args;
  }
  if (s.action === "loop") {
    s.steps = (s.steps || []).map(cleanStepForSave);
  } else {
    delete s.steps;
  }
  return s;
}

function cleanFlowForSave(flow) {
  const out = clone(flow);
  out.steps = (out.steps || []).map(cleanStepForSave);
  out.variables = (out.variables || []).map((v) => {
    const nv = { ...v };
    if (nv.type !== "choice") delete nv.options;
    return nv;
  });
  return out;
}

function locateStep(steps, stepId, parent = null) {
  for (let i = 0; i < (steps || []).length; i += 1) {
    const s = steps[i];
    if (s.id === stepId) return { parent, list: steps, index: i, step: s };
    if (s.steps && s.steps.length) {
      const hit = locateStep(s.steps, stepId, s);
      if (hit) return hit;
    }
  }
  return null;
}

function collectNumbered(steps) {
  const groups = [];
  let n = 0;
  for (const step of steps || []) {
    n += 1;
    const num = n;
    let children = null;
    if (step.action === "loop") {
      children = (step.steps || []).map((child) => {
        n += 1;
        return { step: child, num: n };
      });
    }
    groups.push({ step, num, children });
  }
  return groups;
}

function replaceVarToken(text, oldName, newName) {
  if (typeof text !== "string" || !text) return text;
  return text.split(`{${oldName}}`).join(`{${newName}}`);
}

function propagateVarRename(flow, oldName, newName) {
  const walk = (steps) => {
    for (const s of steps || []) {
      if (s.value) {
        if (s.value.kind === "var" && s.value.name === oldName) s.value.name = newName;
        if (s.value.kind === "fixed" && typeof s.value.value === "string") {
          s.value.value = replaceVarToken(s.value.value, oldName, newName);
        }
      }
      if (s.args && typeof s.args.filename === "string") {
        s.args.filename = replaceVarToken(s.args.filename, oldName, newName);
      }
      if (s.output && typeof s.output.filename === "string") {
        s.output.filename = replaceVarToken(s.output.filename, oldName, newName);
      }
      if (s.check && Array.isArray(s.check.rules)) {
        for (const r of s.check.rules) {
          if (typeof r.value === "string") r.value = replaceVarToken(r.value, oldName, newName);
        }
      }
      if (s.steps && s.steps.length) walk(s.steps);
    }
  };
  walk(flow.steps);
}

function stepBadges(step) {
  const out = [];
  if (step.value && ["var", "column", "item"].includes(step.value.kind)) out.push("var");
  if (step.action === "loop") out.push("loop");
  if (step.action === "check" || (step.check && step.check.rules && step.check.rules.length)) out.push("check");
  if (step.safe_point) out.push("safe");
  if (step.saves_data) out.push("saves");
  return out;
}

function stepValueSummary(step) {
  if (step.action === "loop") return "";
  const v = step.value;
  if (!v) return "";
  if (v.kind === "item") return VALUE_KINDS.item;
  if (v.kind === "fixed") return `${VALUE_KINDS.fixed}：${v.value ?? ""}`;
  if (v.kind === "var") return `變數 {${v.name || ""}}`;
  if (v.kind === "column") return `來源 ${v.source || ""}.${v.column || ""}`;
  if (v.kind === "saved") return `讀值 {${v.name || ""}}`;
  return "";
}

function editorLoopLabel(step) {
  if (step.loop === "elements") return `對「${step.item || ""}」同一排每個項目重複`;
  if (step.over) return `對「${step.over}」的每一列重複`;
  return "對清單的每一列重複";
}

function parseNumOrRaw(raw, integer = false) {
  const trimmed = String(raw ?? "").trim();
  if (!trimmed) return undefined;
  const n = Number(trimmed);
  if (!Number.isFinite(n)) return trimmed;
  if (integer && !Number.isInteger(n)) return n;
  return n;
}

export function FlowEditor({ flow, onBack }) {
  const [original, setOriginal] = useState(null);
  const [draft, setDraft] = useState(null);
  const [elements, setElements] = useState([]);
  const [section, setSection] = useState("steps");
  const [selectedId, setSelectedId] = useState(null);
  const [dragId, setDragId] = useState(null);
  const [problems, setProblems] = useState([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const varAnchors = useRef([]);

  useEffect(() => {
    let alive = true;
    Promise.all([flowsApi.get(flow.id), dictApi.get()])
      .then(([detail, dict]) => {
        if (!alive) return;
        const base = clone(detail.flow || {});
        setOriginal(clone(base));
        setDraft(clone(base));
        varAnchors.current = (base.variables || []).map((v) => v.name || "");
        const names = Object.keys((dict && dict.elements) || {}).sort((a, b) => a.localeCompare(b, "zh-Hant"));
        setElements(names);
        setSelectedId((base.steps && base.steps[0] && base.steps[0].id) || null);
      })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, [flow.id]);

  if (!draft) {
    return h("div", { className: "editor" },
      h("div", { className: "editor__head" },
        h(Btn, { variant: "ghost", size: "small", icon: "chevron-right", className: "back-btn", label: "回到流程清單", onClick: onBack }),
        h("h2", { className: "editor__title" }, flow.name)),
      error ? h(Notice, null, error) : h("p", { className: "empty__text" }, "讀取流程…"));
  }

  const dirty = JSON.stringify(normalize(draft)) !== JSON.stringify(normalize(original));
  const problemsByStep = new Map();
  const topProblems = [];
  for (const p of problems) {
    if (p && p.step) {
      const list = problemsByStep.get(p.step) || [];
      list.push(p.message);
      problemsByStep.set(p.step, list);
    } else if (p && p.message) {
      topProblems.push(p.message);
    }
  }

  const mutate = (fn) => {
    setNotice("");
    setDraft((prev) => {
      const next = clone(prev);
      fn(next);
      return next;
    });
  };

  const revert = () => {
    const base = clone(original);
    setDraft(base);
    varAnchors.current = (base.variables || []).map((v) => v.name || "");
    setProblems([]);
    setError("");
    setNotice("已復原為上次儲存的版本");
  };

  const save = async () => {
    setSaving(true);
    setError("");
    setNotice("");
    setProblems([]);
    try {
      const res = await flowsApi.save(draft.id, cleanFlowForSave(draft));
      const updated = clone((res && res.flow) || cleanFlowForSave(draft));
      setOriginal(clone(updated));
      setDraft(clone(updated));
      varAnchors.current = (updated.variables || []).map((v) => v.name || "");
      setNotice("已儲存");
    } catch (err) {
      setError(err.message);
      const list = Array.isArray(err.problems) ? err.problems : [];
      setProblems(list);
      const firstStep = list.find((p) => p && p.step);
      if (firstStep) {
        setSection("steps");
        setSelectedId(firstStep.step);
      }
    } finally {
      setSaving(false);
    }
  };

  const startBuild = async (stepId = null) => {
    if (dirty) {
      setError(stepId ? "請先儲存或復原，再重新指定元素。" : "請先儲存或復原，再用對話修改。");
      return;
    }
    setError("");
    try {
      await sessionApi.build(draft.id, stepId);
    } catch (err) {
      setError(err.status === 409 ? "已經有進行中的工作，請先把它完成或停止。" : err.message);
    }
  };

  const moveStepRelative = (stepId, dir) => {
    mutate((next) => {
      const loc = locateStep(next.steps, stepId);
      if (!loc) return;
      const { parent, list, index, step } = loc;
      if (!parent) {
        const target = index + dir;
        if (target < 0 || target >= list.length) return;
        list.splice(index, 1);
        list.splice(target, 0, step);
        return;
      }
      const pIdx = next.steps.indexOf(parent);
      const target = index + dir;
      if (target >= 0 && target < list.length) {
        list.splice(index, 1);
        list.splice(target, 0, step);
      } else if (dir < 0) {
        list.splice(index, 1);
        next.steps.splice(pIdx, 0, step);
      } else {
        list.splice(index, 1);
        next.steps.splice(pIdx + 1, 0, step);
      }
    });
  };

  const moveIntoLoop = (stepId) => {
    mutate((next) => {
      const loc = locateStep(next.steps, stepId);
      if (!loc || loc.parent || loc.step.action === "loop") return;
      let targetLoop = null;
      for (let i = loc.index + 1; i < next.steps.length; i += 1) {
        if (next.steps[i].action === "loop") { targetLoop = next.steps[i]; break; }
      }
      if (!targetLoop) {
        for (let i = loc.index - 1; i >= 0; i -= 1) {
          if (next.steps[i].action === "loop") { targetLoop = next.steps[i]; break; }
        }
      }
      if (!targetLoop) return;
      loc.list.splice(loc.index, 1);
      if (!targetLoop.steps) targetLoop.steps = [];
      targetLoop.steps.push(loc.step);
    });
  };

  const moveOutOfLoop = (stepId) => {
    mutate((next) => {
      const loc = locateStep(next.steps, stepId);
      if (!loc || !loc.parent) return;
      const pIdx = next.steps.indexOf(loc.parent);
      loc.list.splice(loc.index, 1);
      next.steps.splice(pIdx + 1, 0, loc.step);
    });
  };

  const deleteStep = (stepId) => {
    mutate((next) => {
      const loc = locateStep(next.steps, stepId);
      if (!loc) return;
      loc.list.splice(loc.index, 1);
      if (selectedId === stepId) {
        const nextSel = loc.list[loc.index] || loc.list[loc.index - 1] || loc.parent || next.steps[0];
        setSelectedId(nextSel ? nextSel.id : null);
      }
    });
  };

  const unwrapLoop = (loopId) => {
    mutate((next) => {
      const idx = next.steps.findIndex((s) => s.id === loopId && s.action === "loop");
      if (idx < 0) return;
      const children = next.steps[idx].steps || [];
      next.steps.splice(idx, 1, ...children);
      setSelectedId(children[0] ? children[0].id : (next.steps[idx] ? next.steps[idx].id : null));
    });
  };

  const dropOnStep = (targetId, draggedOverride = null) => {
    const srcId = draggedOverride || dragId;
    setDragId(null);
    if (!srcId || srcId === targetId) return;
    mutate((next) => {
      const src = locateStep(next.steps, srcId);
      const dst = locateStep(next.steps, targetId);
      if (!src || !dst) return;
      if (src.step.action === "loop" && dst.parent !== null) return; // 迴圈不能巢狀
      if (src.parent === null && dst.parent === null) {
        const oldIdx = src.index;
        src.list.splice(oldIdx, 1);
        const newDst = locateStep(next.steps, targetId);
        const insertAt = oldIdx < dst.index ? newDst.index + 1 : newDst.index;
        next.steps.splice(insertAt, 0, src.step);
      } else if (src.parent && src.parent === dst.parent) {
        const oldIdx = src.index;
        src.list.splice(oldIdx, 1);
        const newDst = locateStep(next.steps, targetId);
        const insertAt = oldIdx < dst.index ? newDst.index + 1 : newDst.index;
        dst.list.splice(insertAt, 0, src.step);
      } else {
        src.list.splice(src.index, 1);
        const newDst = locateStep(next.steps, targetId);
        if (!newDst) return;
        newDst.list.splice(newDst.index, 0, src.step);
      }
    });
  };

  const dropIntoLoop = (loopId, draggedOverride = null) => {
    const srcId = draggedOverride || dragId;
    setDragId(null);
    if (!srcId || srcId === loopId) return;
    mutate((next) => {
      const src = locateStep(next.steps, srcId);
      const loop = next.steps.find((s) => s.id === loopId && s.action === "loop");
      if (!src || !loop || src.step.action === "loop") return;
      src.list.splice(src.index, 1);
      if (!loop.steps) loop.steps = [];
      loop.steps.push(src.step);
    });
  };

  const dropAtTopEnd = (draggedOverride = null) => {
    const srcId = draggedOverride || dragId;
    setDragId(null);
    if (!srcId) return;
    mutate((next) => {
      const src = locateStep(next.steps, srcId);
      if (!src) return;
      src.list.splice(src.index, 1);
      next.steps.push(src.step);
    });
  };

  const groups = collectNumbered(draft.steps);
  const selectedLoc = selectedId ? locateStep(draft.steps, selectedId) : null;
  const hasLoop = (draft.steps || []).some((s) => s.action === "loop");

  return h("div", { className: "editor" },
    h("div", { className: "editor__head" },
      h(Btn, { variant: "ghost", size: "small", icon: "chevron-right", className: "back-btn", label: "回到流程清單", onClick: onBack }),
      h("div", { className: "editor__head-meta" },
        h("p", { className: "runform__eyebrow" }, "編輯流程"),
        h("h2", { className: "editor__title" }, draft.name || "未命名流程")),
      h("div", { className: "editor__actions" },
        h(Btn, { size: "small", variant: "ghost", disabled: !dirty || saving, onClick: revert }, "復原"),
        h(Btn, { size: "small", variant: "primary", disabled: saving, onClick: save }, saving ? "儲存中…" : "儲存"))),

    h("div", { className: "editor__top" },
      h(TextField, {
        id: "ed-flow-name", label: "流程名稱", value: draft.name || "",
        onChange: (v) => mutate((next) => { next.name = v; }),
      }),
      h("div", { className: "editor__subbar" },
        h(Seg, {
          label: "編輯分頁", value: section, onChange: setSection,
          options: [
            { value: "steps", label: "步驟" },
            { value: "vars", label: `變數 (${(draft.variables || []).length})` },
          ],
        }),
        h(Btn, { size: "small", variant: "ghost", onClick: () => startBuild(null) }, "用對話修改"))),

    error ? h(Notice, null, error) : null,
    topProblems.length ? h("ul", { className: "editor-problems", role: "alert" },
      topProblems.map((msg, i) => h("li", { key: i }, msg))) : null,
    notice ? h(Notice, { tone: "neutral" }, notice) : null,

    section === "vars"
      ? h(VariablesPanel, {
        variables: draft.variables || [],
        onChange: (fn) => mutate((next) => { if (!next.variables) next.variables = []; fn(next); }),
        anchorsRef: varAnchors,
      })
      : h("div", { className: "editor-steps" },
        groups.length
          ? h("ol", { className: "chart editor-chart", "aria-label": "可編輯流程圖" },
            groups.map(({ step, num, children }) => h("li", { key: step.id, className: "chart__item" },
              h(EditableNode, {
                step, num, flowSystem: draft.system, selected: selectedId === step.id,
                errors: problemsByStep.get(step.id) || [],
                dragging: dragId === step.id,
                onSelect: () => setSelectedId(step.id),
                onDragStart: () => setDragId(step.id),
                onDragEnd: () => setDragId(null),
                onDrop: (dataId) => dropOnStep(step.id, dataId),
              }),
              step.action === "loop" ? h("div", { className: "chart-loop" },
                h("div", { className: "chart-loop__rail", "aria-hidden": true },
                  h("span", { className: "chart-loop__arrow" }, h(Icon, { name: "chevron-down", size: 10, stroke: 1.8 }))),
                h("span", { className: "chart-loop__label" }, h(Icon, { name: "loop", size: 11 }), editorLoopLabel(step)),
                h("ol", { className: "chart chart--inner" }, (children || []).map((c) => h("li", { key: c.step.id, className: "chart__item" },
                  h(EditableNode, {
                    step: c.step, num: c.num, flowSystem: draft.system, selected: selectedId === c.step.id,
                    errors: problemsByStep.get(c.step.id) || [],
                    dragging: dragId === c.step.id,
                    onSelect: () => setSelectedId(c.step.id),
                    onDragStart: () => setDragId(c.step.id),
                    onDragEnd: () => setDragId(null),
                    onDrop: (dataId) => dropOnStep(c.step.id, dataId),
                  })))),
                h("div", {
                  className: "dropzone dropzone--loop",
                  "data-drop-loop": step.id,
                  onDragOver: (e) => { e.preventDefault(); },
                  onDrop: (e) => { e.preventDefault(); dropIntoLoop(step.id, e.dataTransfer?.getData("text/plain")); },
                }, "拖曳步驟到這個迴圈裡")) : null)),
            h("li", { className: "chart__item editor-chart__tail" },
              h("div", {
                className: "dropzone dropzone--top",
                onDragOver: (e) => { e.preventDefault(); },
                onDrop: (e) => { e.preventDefault(); dropAtTopEnd(e.dataTransfer?.getData("text/plain")); },
              }, "拖曳到最外層最後")))
          : h("div", { className: "empty" }, h("p", { className: "empty__text" }, "流程裡沒有步驟")),

        selectedLoc ? h(StepInspector, {
          loc: selectedLoc,
          flow: draft,
          elements,
          hasLoop,
          errors: problemsByStep.get(selectedLoc.step.id) || [],
          onMutate: (fn) => mutate((next) => {
            const target = locateStep(next.steps, selectedLoc.step.id);
            if (target) fn(target.step, next);
          }),
          onMoveUp: () => moveStepRelative(selectedLoc.step.id, -1),
          onMoveDown: () => moveStepRelative(selectedLoc.step.id, 1),
          onIntoLoop: () => moveIntoLoop(selectedLoc.step.id),
          onOutLoop: () => moveOutOfLoop(selectedLoc.step.id),
          onDelete: () => deleteStep(selectedLoc.step.id),
          onUnwrapLoop: () => unwrapLoop(selectedLoc.step.id),
          onRepoint: () => startBuild(selectedLoc.step.id),
        }) : null));
}

function EditableNode({ step, num, flowSystem, selected, errors, dragging, onSelect, onDragStart, onDragEnd, onDrop }) {
  const badges = stepBadges(step);
  const manual = step.mode === "manual" || step.action === "manual";
  const elementLabel = step.element === "@item" ? "目前這一個項目" : step.element;
  const valLabel = stepValueSummary(step);
  const hasError = errors && errors.length > 0;
  return h("div", {
    className: "node node--edit",
    draggable: true,
    role: "button",
    tabIndex: 0,
    "data-step-id": step.id,
    "data-selected": selected ? "" : undefined,
    "data-error": hasError ? "" : undefined,
    "data-dragging": dragging ? "" : undefined,
    "aria-pressed": selected,
    onClick: onSelect,
    onKeyDown: (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(); }
    },
    onDragStart: (e) => {
      e.dataTransfer?.setData("text/plain", step.id);
      if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      onDragStart();
    },
    onDragEnd,
    onDragOver: (e) => { e.preventDefault(); },
    onDrop: (e) => {
      e.preventDefault();
      e.stopPropagation();
      onDrop(e.dataTransfer?.getData("text/plain"));
    },
  },
    h("span", { className: "node__grip", "aria-hidden": true }, h(Icon, { name: "grip", size: 12 }), h(SystemIcon, { system: step.system || flowSystem || "web", size: 14 })),
    h("div", { className: "node__body" },
      h("div", { className: "node__head" },
        h("span", { className: "node__title" }, h("span", { className: "node__num" }, `${num}`), step.title || ACTIONS[step.action] || "步驟"),
        h("span", { className: "node__mode", "data-manual": manual ? "" : undefined }, manual ? "手動" : MODES[step.mode] || "自動")),
      h("div", { className: "node__meta" },
        h("span", null, ACTIONS[step.action] || "動作"),
        elementLabel ? h("span", null, `「${elementLabel}」`) : null,
        valLabel ? h("span", { className: "node__value" }, valLabel) : null),
      badges.length ? h(StepBadges, { badges }) : null,
      hasError ? h("ul", { className: "node__errors", role: "alert" },
        errors.map((msg, i) => h("li", { key: i, className: "node__error" }, msg))) : null));
}

function StepInspector({
  loc, flow, elements, hasLoop, errors, onMutate,
  onMoveUp, onMoveDown, onIntoLoop, onOutLoop, onDelete, onUnwrapLoop, onRepoint,
}) {
  const { step, parent, list, index } = loc;
  const inElementLoop = !!(parent && parent.action === "loop" && parent.loop === "elements");
  const isLoop = step.action === "loop";
  const canMoveUp = parent ? true : index > 0;
  const canMoveDown = parent ? true : index < list.length - 1;
  const canRepoint = (ELEMENT_ACTIONS.has(step.action) && step.element !== "@item")
    || (isLoop && step.loop === "elements");
  const varNames = (flow.variables || []).map((v) => v.name).filter(Boolean);
  const sourceNames = (flow.sources || []).map((s) => s.name).filter(Boolean);
  const args = step.args || {};
  const allowedCues = Array.isArray(args.cues) ? args.cues : [];

  const elOptions = elements.map((name) => ({ value: name, label: name }));
  if (inElementLoop || step.element === "@item") {
    elOptions.unshift({ value: "@item", label: "目前這一個項目" });
  }
  if (step.element && step.element !== "@item" && !elements.includes(step.element)) {
    elOptions.push({ value: step.element, label: step.element });
  }

  const valueKinds = ["fixed", "var", "column", "saved"];
  if (inElementLoop || (step.value && step.value.kind === "item")) valueKinds.push("item");
  const val = step.value || { kind: "fixed", value: "" };

  const setArg = (key, value) => onMutate((s) => {
    if (!s.args) s.args = {};
    if (value === undefined || value === "") delete s.args[key];
    else s.args[key] = value;
  });

  const toggleCue = (cueKey, on) => onMutate((s) => {
    if (!s.args) s.args = {};
    const cur = Array.isArray(s.args.cues) ? [...s.args.cues] : [];
    const next = on ? (cur.includes(cueKey) ? cur : [...cur, cueKey]) : cur.filter((k) => k !== cueKey);
    if (next.length) s.args.cues = next;
    else delete s.args.cues;
  });

  return h("section", { className: "editor-panel", role: "region", "aria-label": "步驟設定" },
    h("div", { className: "editor-panel__head" },
      h("h3", { className: "editor-panel__title" }, `步驟設定：${step.title || ACTIONS[step.action] || "步驟"}`),
      h("div", { className: "editor-panel__tools" },
        h(Btn, { size: "small", variant: "ghost", disabled: !canMoveUp, onClick: onMoveUp }, "上移"),
        h(Btn, { size: "small", variant: "ghost", disabled: !canMoveDown, onClick: onMoveDown }, "下移"),
        !parent && !isLoop && hasLoop ? h(Btn, { size: "small", variant: "ghost", onClick: onIntoLoop }, "移進迴圈") : null,
        parent ? h(Btn, { size: "small", variant: "ghost", onClick: onOutLoop }, "移出迴圈") : null,
        canRepoint ? h(Btn, { size: "small", variant: "secondary", icon: "cursor", onClick: onRepoint }, "重新指定") : null,
        isLoop ? h(Btn, { size: "small", variant: "ghost", onClick: onUnwrapLoop }, "刪除迴圈（保留子步驟）") : null,
        h(Btn, { size: "small", variant: "danger", icon: "trash", onClick: onDelete }, "刪除步驟"))),

    errors.length ? h(Notice, null, errors.join("；")) : null,

    h("div", { className: "editor-panel__fields" },
      h(TextField, {
        id: "ed-step-title", label: "步驟標題", value: step.title || "",
        onChange: (v) => onMutate((s) => { s.title = v; }),
      }),

      !isLoop && step.action !== "manual" ? h("div", { className: "editor-field-row" },
        h("span", { className: "ss-field__label" }, "執行方式"),
        h(Seg, {
          label: "執行方式", value: step.mode || "auto",
          options: [{ value: "auto", label: "自動" }, { value: "confirm", label: "確認後做" }, { value: "manual", label: "手動" }],
          onChange: (v) => onMutate((s) => { s.mode = v; }),
        })) : null,

      step.action === "manual" || step.mode === "manual" ? h(TextField, {
        id: "ed-step-text", label: "手動說明", value: step.text || "",
        onChange: (v) => onMutate((s) => { s.text = v; }),
      }) : null,

      h("div", { className: "editor-checks" },
        h(CheckBox, {
          id: "ed-safe-point", label: "安全點（出錯重開可從這裡接續）", checked: !!step.safe_point,
          onChange: (on) => onMutate((s) => { s.safe_point = on; }),
        }),
        h(CheckBox, {
          id: "ed-saves-data", label: "會改資料（存檔／過帳，執行前停下來給你按）", checked: !!step.saves_data,
          onChange: (on) => onMutate((s) => { s.saves_data = on; }),
        })),

      ELEMENT_ACTIONS.has(step.action) ? h(SelectField, {
        id: "ed-step-element", label: "目標元素", value: step.element || "", options: elOptions,
        onChange: (v) => onMutate((s) => { s.element = v || null; }),
      }) : null,

      step.action === "key" ? h(TextField, {
        id: "ed-step-key", label: "按鍵名稱", value: args.key || "",
        onChange: (v) => setArg("key", v),
      }) : null,

      step.action === "read" ? h(TextField, {
        id: "ed-step-into", label: "讀到的值存成變數", value: step.into || "",
        onChange: (v) => onMutate((s) => { s.into = v; }),
      }) : null,

      step.action === "download" ? h(TextField, {
        id: "ed-step-dl-file", label: "下載檔名", value: args.filename || "",
        onChange: (v) => setArg("filename", v),
      }) : null,

      step.action === "input" ? h("div", { className: "editor-subbox" },
        h(SelectField, {
          id: "ed-val-kind", label: "值的來源", value: val.kind || "fixed",
          options: valueKinds.map((k) => ({ value: k, label: VALUE_KINDS[k] || k })),
          onChange: (kind) => onMutate((s) => {
            if (kind === "item") s.value = { kind: "item" };
            else if (kind === "var") s.value = { kind: "var", name: varNames[0] || "" };
            else if (kind === "column") s.value = { kind: "column", source: (parent && parent.over) || sourceNames[0] || "", column: "" };
            else if (kind === "saved") s.value = { kind: "saved", name: "" };
            else s.value = { kind: "fixed", value: "" };
          }),
        }),
        val.kind === "fixed" ? h(TextField, {
          id: "ed-val-fixed", label: "固定值", value: val.value ?? "",
          onChange: (v) => onMutate((s) => { s.value = { ...(s.value || { kind: "fixed" }), kind: "fixed", value: v }; }),
        }) : null,
        val.kind === "var" ? h(SelectField, {
          id: "ed-val-var", label: "選擇變數", value: val.name || "",
          options: varNames.includes(val.name) ? varNames : (val.name ? [...varNames, val.name] : varNames),
          onChange: (v) => onMutate((s) => { s.value = { ...(s.value || { kind: "var" }), kind: "var", name: v }; }),
        }) : null,
        val.kind === "column" ? h("div", { className: "editor-grid2" },
          h(SelectField, {
            id: "ed-val-source", label: "資料來源", value: val.source || "",
            options: sourceNames.includes(val.source) ? sourceNames : (val.source ? [...sourceNames, val.source] : sourceNames),
            onChange: (v) => onMutate((s) => { s.value = { ...(s.value || { kind: "column" }), kind: "column", source: v }; }),
          }),
          h(TextField, {
            id: "ed-val-col", label: "欄名", value: val.column || "",
            onChange: (v) => onMutate((s) => { s.value = { ...(s.value || { kind: "column" }), kind: "column", column: v }; }),
          })) : null,
        val.kind === "saved" ? h(TextField, {
          id: "ed-val-saved", label: "前面讀值的名稱", value: val.name || "",
          onChange: (v) => onMutate((s) => { s.value = { ...(s.value || { kind: "saved" }), kind: "saved", name: v }; }),
        }) : null) : null,

      step.action === "input" ? h("div", { className: "editor-subbox" },
        h(CheckBox, {
          id: "ed-table-on", label: "每一列填到表格的下一列", checked: !!step.table,
          onChange: (on) => onMutate((s) => {
            s.table = on ? { start_row: 0, overflow: "scroll", every: 0 } : null;
          }),
        }),
        step.table ? h("div", { className: "editor-table-fields" },
          h(TextField, {
            id: "ed-table-start", label: "起始列（從 0 起算）", value: step.table.start_row ?? 0,
            onChange: (v) => onMutate((s) => { if (s.table) s.table.start_row = parseNumOrRaw(v, true) ?? 0; }),
          }),
          h(SelectField, {
            id: "ed-table-overflow", label: "可見列用完時", value: step.table.overflow || "scroll",
            options: Object.entries(OVERFLOWS).map(([k, lbl]) => ({ value: k, label: lbl })),
            onChange: (v) => onMutate((s) => { if (s.table) s.table.overflow = v; }),
          }),
          step.table.overflow === "button" || Number(step.table.every) > 0 ? h("div", { className: "editor-grid2" },
            h(SelectField, {
              id: "ed-table-btn", label: "新增列按鈕", value: step.table.button || "", options: elOptions.filter((o) => o.value !== "@item"),
              onChange: (v) => onMutate((s) => { if (s.table) s.table.button = v || null; }),
            }),
            h(TextField, {
              id: "ed-table-every", label: "每幾列按一次（0＝用完才按）", value: step.table.every ?? 0,
              onChange: (v) => onMutate((s) => { if (s.table) s.table.every = parseNumOrRaw(v, true) ?? 0; }),
            })) : null) : null) : null,

      isLoop ? h("div", { className: "editor-subbox" },
        h("span", { className: "ss-field__label" }, "迴圈類型"),
        h(Seg, {
          label: "迴圈類型", value: step.loop || "rows",
          options: [{ value: "rows", label: "對清單重複" }, { value: "elements", label: "對一排項目重複" }],
          onChange: (kind) => onMutate((s) => { s.loop = kind; }),
        }),
        (step.loop || "rows") === "rows"
          ? h(SelectField, {
            id: "ed-loop-over", label: "資料來源", value: step.over || "",
            options: sourceNames.includes(step.over) ? sourceNames : (step.over ? [...sourceNames, step.over] : sourceNames),
            onChange: (v) => onMutate((s) => { s.over = v; }),
          })
          : h("div", { className: "editor-loop-el" },
            h(SelectField, {
              id: "ed-loop-item", label: "代表項目", value: step.item || "", options: elements,
              onChange: (v) => onMutate((s) => { s.item = v; }),
            }),
            h("div", { className: "editor-field-row" },
              h("span", { className: "ss-field__label" }, "執行時選擇方式"),
              h(Seg, {
                label: "執行時選擇方式", value: step.pick || "ask",
                options: [{ value: "ask", label: "每次讓我打勾" }, { value: "all", label: "全部自動做" }],
                onChange: (v) => onMutate((s) => { s.pick = v; }),
              })),
            h(SelectField, {
              id: "ed-loop-back", label: "回起點頁方式", value: step.back || "auto",
              options: Object.entries(LOOP_BACKS).map(([k, lbl]) => ({ value: k, label: lbl })),
              onChange: (v) => onMutate((s) => { s.back = v; }),
            }))) : null,

      step.action === "copy_table" && step.output ? h("div", { className: "editor-subbox" },
        step.output.kind !== "open_workbook" ? h(TextField, {
          id: "ed-out-file", label: "輸出檔名", value: step.output.filename || "",
          onChange: (v) => onMutate((s) => { if (s.output) s.output.filename = v; }),
        }) : null,
        step.output.kind === "open_workbook" ? h(TextField, {
          id: "ed-out-cell", label: "起始儲存格", value: step.output.cell || "A1",
          onChange: (v) => onMutate((s) => { if (s.output) s.output.cell = v; }),
        }) : null,
        h(CheckBox, {
          id: "ed-out-header", label: "寫入標題列", checked: step.output.header !== false,
          onChange: (on) => onMutate((s) => { if (s.output) s.output.header = on; }),
        })) : null,

      h("details", { className: "editor-adv" },
        h("summary", { className: "editor-adv__summary" }, "進階設定"),
        h("div", { className: "editor-adv__body" },
          h(TextField, {
            id: "ed-adv-timeout", label: "等待逾時（秒）", value: args.timeout ?? "", placeholder: "預設 10",
            onChange: (v) => setArg("timeout", parseNumOrRaw(v, false)),
          }),
          h(TextField, {
            id: "ed-adv-retries", label: "自動重試次數", value: args.retries ?? "", placeholder: "預設 0",
            onChange: (v) => setArg("retries", parseNumOrRaw(v, true)),
          }),
          h(TextField, {
            id: "ed-adv-conf", label: "最低信心（0 到 1）", value: args.min_confidence ?? "", placeholder: "選填，例如 0.8",
            onChange: (v) => setArg("min_confidence", parseNumOrRaw(v, false)),
          }),
          h("div", { className: "editor-cues" },
            h("span", { className: "ss-field__label" }, "允許使用的線索（不勾代表全部）"),
            h("div", { className: "editor-cues__grid" },
              CUE_KEYS.map((k) => h(CheckBox, {
                key: k, id: `ed-cue-${k}`, label: CUE_LABELS[k] || k, checked: allowedCues.includes(k),
                onChange: (on) => toggleCue(k, on),
              })))),
          h(CheckBox, {
            id: "ed-adv-wait-ready", label: "執行完等畫面就緒", checked: !!args.wait_ready,
            onChange: (on) => setArg("wait_ready", on ? true : undefined),
          })))));
}

function VariablesPanel({ variables, onChange, anchorsRef }) {
  const addVar = () => {
    anchorsRef.current.push("");
    onChange((flow) => {
      flow.variables.push({ name: "", label: "", type: "text", default: "", required: true });
    });
  };
  const removeVar = (i) => {
    anchorsRef.current.splice(i, 1);
    onChange((flow) => { flow.variables.splice(i, 1); });
  };
  const renameVar = (i, newName) => {
    const oldAnchor = anchorsRef.current[i] || "";
    onChange((flow) => {
      const target = flow.variables[i];
      if (!target) return;
      target.name = newName;
      if (newName && oldAnchor && newName !== oldAnchor) {
        propagateVarRename(flow, oldAnchor, newName);
      }
    });
    if (newName) anchorsRef.current[i] = newName;
  };
  const setVar = (i, key, val) => onChange((flow) => {
    if (flow.variables[i]) flow.variables[i][key] = val;
  });

  return h("div", { className: "editor-vars", role: "region", "aria-label": "變數設定" },
    h("div", { className: "editor-vars__head" },
      h("p", { className: "home__sub" }, "執行前表單要填的欄位；改名會自動更新用到它的步驟。"),
      h(Btn, { size: "small", variant: "secondary", icon: "plus", onClick: addVar }, "新增變數")),
    variables.length ? variables.map((v, i) => h("div", { key: i, className: "var-card" },
      h("div", { className: "var-card__head" },
        h("span", { className: "var-card__title" }, v.label || v.name || `變數 ${i + 1}`),
        h(Btn, { size: "small", variant: "ghost", icon: "trash", label: `刪除變數 ${v.name || i + 1}`, onClick: () => removeVar(i) })),
      h("div", { className: "var-card__fields" },
        h(TextField, {
          id: `var-${i}-name`, label: "變數名稱", value: v.name || "",
          onChange: (val) => renameVar(i, val),
        }),
        h(TextField, {
          id: `var-${i}-label`, label: "顯示標籤", value: v.label || "",
          onChange: (val) => setVar(i, "label", val),
        }),
        h(SelectField, {
          id: `var-${i}-type`, label: "類型", value: v.type || "text",
          options: Object.entries(VAR_TYPES).map(([k, lbl]) => ({ value: k, label: lbl })),
          onChange: (val) => setVar(i, "type", val),
        }),
        h(TextField, {
          id: `var-${i}-default`, label: "預設值", value: v.default || "",
          onChange: (val) => setVar(i, "default", val),
        }),
        v.type === "choice" ? h(TextField, {
          id: `var-${i}-options`, label: "下拉選項（用逗號分隔）",
          value: Array.isArray(v.options) ? v.options.join(", ") : "",
          onChange: (val) => setVar(i, "options", val.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean)),
        }) : null,
        h(TextField, {
          id: `var-${i}-pattern`, label: "格式檢查（正規表示式）", value: v.pattern || "",
          onChange: (val) => setVar(i, "pattern", val || null),
        }),
        h(TextField, {
          id: `var-${i}-hint`, label: "提示文字", value: v.hint || "",
          onChange: (val) => setVar(i, "hint", val || null),
        }),
        h(CheckBox, {
          id: `var-${i}-req`, label: "必填", checked: v.required !== false,
          onChange: (on) => setVar(i, "required", on),
        }))))
      : h("div", { className: "empty" }, h("p", { className: "empty__text" }, "這個流程還沒有設定變數。")));
}
