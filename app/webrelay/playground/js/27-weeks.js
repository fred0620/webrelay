"use strict";
// 每週一組的清單：class 混著每個項目自己的編號，種類混合，最後有一個藏起來的空白範本。全部是假資料。
const query = new URLSearchParams(location.search);
const redesigned = query.get("v") === "2";
const names = redesigned
  ? { box: "week-card", head: "week-title", list: "entries", item: "entry", link: "entry-link" }
  : { box: "context_module", head: "name", list: "ig-list", item: "context_module_item", link: "ig-title" };
const KINDS = [["講義", "pdf"], ["投影片", "pptx"], ["測驗", ""], ["補充", "pdf"]];
const root = document.querySelector("#modules");

const make = (tag, className, text) => {
  const el = document.createElement(tag);
  el.className = className;
  if (text) el.textContent = text;
  return el;
};

let number = 370000;
const group = (week) => {
  const box = make("section", names.box);
  box.append(make("h2", names.head, week ? `第 ${week} 週` : ""));
  const list = make("ul", names.list);
  for (const [i, [word, ext]] of (week ? KINDS : KINDS.slice(0, 1)).entries()) {
    number += 1;
    const item = make("li", `${names.item} ${ext ? "attachment" : "quiz"} item_${number}`);
    const title = `第${week}週${word}${i + 1}` + (ext ? `.${ext}` : "");
    const link = make("a", names.link, week ? title : "");
    link.href = `data:application/octet-stream,${encodeURIComponent(title)}`;
    link.download = title;
    item.append(make("span", "type", ext ? "檔案" : "測驗"), " ", link);
    list.append(item);
  }
  box.append(list);
  return box;
};

const weeks = Math.min(20, Number(query.get("weeks")) || 4);
for (let week = 1; week <= weeks; week += 1) root.append(group(week));
const template = group(0);
template.style.display = "none";
root.append(template);
