"use strict";
const params = new URLSearchParams(location.search);
const report = params.get("report");
const mode = params.get("mode") || "tab";
const code = document.querySelector("#code");
const reports = document.querySelector("#reports");
if (report) {
    document.querySelector("#search").hidden = true;
    document.querySelector("#detail").hidden = false;
    document.querySelector("#date").textContent = report;
    for (let j = 1; j <= 3; j++) {
        const link = document.createElement("a");
        link.textContent = link.download = "F" + j + ".pdf";
        link.href = "data:application/pdf," + encodeURIComponent(report + "-F" + j);
        document.querySelector("#files").appendChild(document.createElement("li")).append(link);
    }
} else {
    let timer;
    code.oninput = () => {
        clearTimeout(timer);
        reports.setAttribute("aria-busy", "true");
        timer = setTimeout(() => {
            reports.replaceChildren();
            for (let i = 1; i <= 4; i++) {
                const link = document.createElement("a");
                link.textContent = "R" + i;
                link.href = "?report=" + encodeURIComponent(code.value + "-R" + i);
                if (mode === "tab") link.target = "_blank";
                reports.appendChild(document.createElement("li")).append(link);
            }
            reports.removeAttribute("aria-busy");
        }, 650);
    };
    if (mode === "same") {
        const saved = sessionStorage.getItem("company");
        if (saved) {
            code.value = saved;
            code.oninput();
        }
        reports.onclick = () => sessionStorage.setItem("company", code.value);
    }
}
