"""批次步驟的安全判斷與建立精靈共用的網址推論。"""
from dataclasses import replace
import re
from urllib.parse import quote, urlsplit

from ..contracts.errors import UserError
from .variables import expand_url


_WRITE_ZH = re.compile("存檔|儲存|送出|刪除|簽核|過帳|核准|確認|申請|更新|新增|匯入")
_WRITE_EN = frozenset(
    "save submit send delete remove sign post approve reject confirm apply update add new create insert import upload".split()
)
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def _button_selector(selector):
    # 屬性值中的空白不分隔選擇器。祖先的名稱不代表按鈕的用途。
    parts = re.findall(r"(?:\[[^\]]*\]|[^\s>+~\[])+", str(selector or ""))
    return parts[-1] if parts else ""


def needs_query_confirmation(*clues, selector=None):
    for clue in (*clues, _button_selector(selector)):
        text = str(clue or "")
        if _WRITE_ZH.search(text):
            return True
        for word in re.findall(r"[A-Za-z]+", text):
            if word.lower() in _WRITE_EN or any(part.lower() in _WRITE_EN for part in _CAMEL.split(word)):
                return True
    return False


def confirm_click(step, ask, explain=None):
    """記錄時由對話確認。只有明確選擇純查詢才保留這一步。"""
    if step.kind != "click" or not needs_query_confirmation(step.text, step.label, step.title, selector=step.css):
        return step
    if ask("按這個會改到網站上的資料嗎？", ["會", "不會，只是查詢"]) != "不會，只是查詢":
        if explain:
            explain("這個版本只能收集資料，不能修改網站上的資料。")
        return None
    return replace(step, query=True)


def infer_url_template(field, examples):
    """用兩組 (代碼, 網址) 驗證只有一個可替換的位置。"""
    if len(examples) != 2:
        return None
    (a, first), (b, second) = examples
    if not a or not b or a == b:
        return None
    candidates = []
    encoded = quote(a, safe="")
    for pos in (m.start() for m in re.finditer(re.escape(encoded), first)):
        template = first[:pos] + "{" + field + "}" + first[pos + len(encoded):]
        try:
            if expand_url(template, {field: b}) == second:
                candidates.append(template)
        except UserError:
            continue
    return candidates[0] if len(candidates) == 1 else None


def checked_host(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and "\\" not in parts.netloc and not any(c.isspace() for c in parts.netloc)):
            return parts.hostname
    except ValueError:
        pass
    raise UserError("網址必須是完整的 http 或 https 網址")


def confirm_hosts(urls, ask):
    hosts = list(dict.fromkeys(checked_host(url) for url in urls))
    return hosts if hosts and ask(hosts) else []
