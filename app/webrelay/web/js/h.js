// React 與 Stageshow 的共用入口：h() 代替 JSX（不用 build 工具），S 是 Stageshow 元件。
// React、ReactDOM、Stageshow 由 index.html 以一般 <script> 先載入，掛在 window 上。

export const React = window.React;
export const ReactDOM = window.ReactDOM;
export const S = window.Stageshow;
export const { useState, useEffect, useRef, useMemo, useCallback, useLayoutEffect, Fragment } = React;

/** h(type, props, ...children)：React.createElement 的簡寫，props 可省略。 */
export function h(type, props, ...children) {
  if (props == null || typeof props !== "object" || Array.isArray(props) || React.isValidElement(props)) {
    if (props !== undefined && props !== null) children.unshift(props);
    props = null;
  }
  return React.createElement(type, props, ...children);
}

/** 把 class 名稱串起來，略過空值。 */
export function cx(...names) {
  return names.filter(Boolean).join(" ");
}
