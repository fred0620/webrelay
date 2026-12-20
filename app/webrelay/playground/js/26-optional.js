"use strict";
const code = document.querySelector("#code");
const notice = document.querySelector("#notice");
const reason = document.querySelector("#reason");
code.oninput = () => {
    notice.hidden = code.value !== "A";
    document.querySelector("#opinion").hidden = notice.hidden;
    reason.hidden = !notice.hidden;
    reason.textContent = "無" + code.value;
};
notice.querySelector("button").onclick = () => { notice.hidden = true; };
document.querySelector("#audit").onclick = () => {
    document.querySelector("#answer").textContent = "查核" + code.value;
};
