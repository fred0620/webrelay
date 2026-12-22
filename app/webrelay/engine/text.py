"""引擎的對話文字與選項 id。

選項 id 是固定英文字串（前端不解讀意思，只送回來）；給人看的字是白話正體中文。
要改措辭改這裡就好，流程邏輯不用動。
"""
from __future__ import annotations

from ..contracts.messages import Option

# ---------- 選項 id ----------
# 系統
SAP, WEB = "sap", "web"
CURRENT = "current"            # 用已經開著的 SAP
# 下一步要怎麼做
AUTO, MANUAL, SAFE, LOOP, CHECK, EDIT, FINISH = "auto", "manual", "safe", "loop", "check", "edit", "finish"
LOOP_ROWS, LOOP_ELEMENTS, END_LOOP, USE_ITEM = "loop_rows", "loop_elements", "end_loop", "use_item"
# 元素迴圈選擇與回起點
PICK_ASK, PICK_ALL = "ask", "all"
BACK_AUTO, BACK_BACK, BACK_REOPEN, BACK_REPLAY = "auto", "back", "reopen", "replay"
# 動作種類
CLICK, INPUT, KEY, READ, DOWNLOAD, COPY, WAIT, ALV_EXPORT, SAVES = (
    "click", "input", "key", "read", "download", "copy", "wait", "alv_export", "saves")
# 通用
YES, NO, AGAIN, LIST, CANCEL, DONE, STOP, CONTINUE, SKIP, DO, SELF = (
    "yes", "no", "again", "list", "cancel", "done", "stop", "continue", "skip", "do", "self")
REDO, DELETE = "redo", "delete"
# 指給我看
POINT = "point"
# 複製表格
NEW_FILE, OPEN_BOOK, SAP_EXPORT = "new_file", "open_workbook", "sap_export"
APPEND, CLEAR = "append", "clear"
# 等待
WAIT_ELEMENT, WAIT_READY = "element", "ready"
# 迴圈資料來源
PASTE, EXCEL = "paste", "excel"
# 修改流程
AFTER, CHANGE, REMOVE, BACK = "after", "change", "remove", "back"
# 流程完成
SAVE, TRY, MORE = "save", "try", "more"
# 出錯
RERUN, RERUN_TO, RETRY = "rerun", "rerun_to", "retry"
# 檢查規則（與 model.Rule.kind 相同）
RULE_KINDS = ["count", "sum", "exists", "not_empty", "equals"]
# 按鍵
KEYS = ["Enter", "Tab", "F8", "F3", "Escape"]


def opt(id: str, label: str, tone: str = "default", hint: str | None = None) -> Option:
    return Option(id=id, label=label, tone=tone, hint=hint)


# ---------- 建立 ----------
INTRO = "我們來建立一個新流程。我會一步一步問，你也可以隨時自己操作。"
INTRO_EDIT = "我們來修改「{name}」。目前的步驟："
ASK_NAME = "這個流程要做什麼？幫它取個名字。"
ASK_SYSTEM = "要操作哪個系統？"
SYSTEM_OPTIONS = [opt(SAP, "SAP"), opt(WEB, "網頁", "primary")]
ASK_URL = "網址是什麼？我會開一個瀏覽器視窗，等它載入完成。"
ASK_CONNECTION = "要用哪個 SAP 連線？"
CURRENT_SAP = "用已經開著的 SAP"
ASK_TCODE = "交易代碼是什麼？（例如 VA05）"
OPEN_FAILED = "開不起來：{reason}。請再確認一次。"
OPENED = "已經開好了。這一步會當作安全點：之後出錯時可以從這裡重來。"

ASK_NEXT = "下一步要怎麼做？"
NEXT_OPTIONS = [opt(AUTO, "自動：我來做", "primary"), opt(MANUAL, "手動：你自己做"),
                opt(LOOP_ROWS, "對清單重複"), opt(LOOP_ELEMENTS, "對畫面上的一排東西重複"),
                opt(CHECK, "加檢查點"), opt(SAFE, "標記安全點")]
LOOP_NEXT_OPTIONS = [opt(AUTO, "自動：我來做", "primary"), opt(MANUAL, "手動：你自己做"),
                     opt(CHECK, "加檢查點"), opt(SAFE, "標記安全點"), opt(END_LOOP, "這一輪結束")]
EDIT_OPTION = opt(EDIT, "修改前面的步驟")
FINISH_OPTION = opt(FINISH, "流程完成")

ASK_ACTION = "要我做什麼？"
ACTION_LABELS = {CLICK: "點按鈕", INPUT: "輸入", KEY: "按鍵", READ: "讀值", DOWNLOAD: "下載",
                 COPY: "複製表格到 Excel", WAIT: "等待", CHECK: "檢查點", ALV_EXPORT: "ALV 匯出",
                 SAVES: "按會改資料的按鈕（存檔、過帳）"}
KIND_WORDS = {"field": "欄位", "button": "按鈕", "table": "表格", "any": "東西"}

ASK_POINT = "請在畫面上點那個{word}。"
POINT_OPTIONS = [opt(LIST, "從清單選"), opt(CANCEL, "取消")]
ASK_IS_THIS = "是「{label}」這個{word}嗎？"
IS_THIS_OPTIONS = [opt(YES, "對", "primary"), opt(AGAIN, "不是，重新指"), opt(LIST, "從清單選")]
ASK_FROM_LIST = "從畫面上的元素選一個："
EMPTY_SCAN = "畫面上找不到可以操作的元素，請再指一次。"
ASK_ELEMENT_NAME = "幫它取個名字（之後在流程與字典裡都用這個名字）。"
NAME_TAKEN = "字典裡已經有叫「{name}」的元素了，請換一個名字。"
REUSED = "字典裡已經有這個元素，叫「{name}」，直接用它。"
SAVED_ELEMENT = "已記錄「{name}」到元素字典"
PAGE_CHANGED = "已記下「{label}」，畫面已經換頁，沒辦法再框給你看。"
POINT_UNKNOWN = "我沒認出你點的是哪個東西。請再點一次，或按「從清單選」。"
SAP_LOGIN = "請在 SAP 視窗登入，登入後我會繼續。"
SAP_ALREADY_DONE = "已記下「{title}」，剛才在 SAP 點的那一下算做完了，不再重複點。"

ASK_VALUE = "值從哪裡來？"
VALUE_KINDS = {"固定值": "fixed", "執行前填寫": "var", "清單的某一欄": "column",
               "Excel 欄位": "column", "前面讀到的值": "saved", "項目的文字": "item"}
VALUE_OPTIONS_BASE = ["固定值", "執行前填寫", "清單的某一欄", "前面讀到的值"]
ASK_INTO = "讀到的值要存成什麼名字？"
ASK_FILENAME = "檔名要叫什麼？可以用 {變數名稱}、{date}（日期）。"
ASK_KEY = "要按哪個鍵？"
ASK_WAIT = "要等什麼？"
WAIT_OPTIONS = [opt(WAIT_ELEMENT, "等某個東西出現", "primary"), opt(WAIT_READY, "等畫面就緒")]
ASK_WAIT_SECONDS = "最多等幾秒？"
ASK_COLUMNS = "要哪些欄？（都不選＝全部）"
ASK_WHERE = "寫到哪裡？"
ASK_BOOK = "寫到哪個活頁簿、哪個工作表、從哪格開始？"
NO_BOOKS = "目前沒有開著的 Excel 活頁簿。請先打開，或改選其他寫法。"
ASK_WRITE = "每次怎麼寫？"
WRITE_OPTIONS = [opt(APPEND, "接在最後一列下面", "primary"), opt(CLEAR, "清空內容後重寫（保留格式，清之前會再問你一次）")]
ASK_CHECK_KINDS = "要檢查什麼？"
RULE_LABELS = {"count": "筆數", "sum": "某欄合計", "exists": "東西存在", "not_empty": "值不能空",
               "equals": "等於某值", "columns": "欄位存在"}
ASK_CHECK_RULES = "檢查的規則是什麼？"
ASK_CHECK_SHOW = "執行時要顯示哪些東西給你看？"
SAVES_DETECTED = "這個按鈕看起來會改資料，執行時會停在這裡，請你自己按。"
SAVES_NOT_DONE = "這一步會改資料，建立時不會幫你按。"
TRIED = "我做了一次「{title}」。看起來對嗎？"
TRY_FAILED = "這一步沒做成：{reason}"
TRIED_OPTIONS = [opt(YES, "對，繼續", "primary"), opt(REDO, "重做這一步"), opt(DELETE, "刪掉這一步", "danger")]
TRY_VALUE = "試做時「{name}」要填什麼？"
YES_NO_OPTIONS = [opt(YES, "是", "primary"), opt(NO, "不是")]
ASK_TABLE_FILL = "這個欄位在表格裡。每一列填到表格的下一列嗎？"
TABLE_OVERFLOW_ASK = "表格看得見的列都填完了，請先捲動或新增一列再繼續。"
TABLE_OVERFLOW_OPTIONS = [opt(RETRY, "好了，再試一次", "primary"), opt(SKIP, "略過這一步"), opt(STOP, "停止", "danger")]

ASK_MANUAL = "請在畫面上操作，做完按「我做完了」。我會記下你做了什麼。"
MANUAL_OPTIONS = [opt(DONE, "我做完了", "primary")]
ASK_TO_AUTO = "我記下了這些動作，要把哪些改成自動？（都不選＝都留給人做）"
ASK_MANUAL_TEXT = "留給人做的部分，要寫什麼提醒？（執行時會顯示）"
SAFE_MARKED = "好，下一步會從現在這個畫面開始；之後出錯時可以從這裡重來。"

ASK_SOURCE = "對什麼重複？"
SOURCE_OPTIONS = [opt(PASTE, "執行前貼上的多列", "primary"), opt(EXCEL, "Excel 檔")]
ASK_SOURCE_NAME = "幫這份清單取個名字。"
ASK_EXCEL = "Excel 檔在哪裡、用哪個工作表？"
ASK_RANGE = "從哪一步到哪一步要重複？（選連續的幾步）"
RANGE_GAP = "要重複的步驟要連在一起，請重新選。"
NO_LOOP_STEPS = "目前還沒有可以重複的步驟，先加幾步再設定。"
LOOP_SET = "好，這幾步會對「{source}」的每一列各做一次。"
LOOP_ROWS_STARTED = "好，接下來加的步驟都會對「{source}」的每一列重複。做完請按「這一輪結束」。"
LOOP_ELEMENTS_STARTED = "好，接下來加的步驟都會對「{item}」同一排每個項目重複。做完請按「這一輪結束」。"
LOOP_ENDED = "這一輪設定好了，回到主流程。"
LOOP_EMPTY = "這個迴圈裡還沒有步驟，要取消這個迴圈嗎？"
ASK_POINT_ITEM = "請在畫面上點其中一個項目，我會找出同一排相似的東西。"
SIMILAR_FOUND = "在畫面上找到這 {n} 個項目：\n{items}\n找得對嗎？"
PAGE = "page"
SIMILAR_PAGE = "整頁共 {n} 個都要"
SIMILAR_OPTIONS = [opt(YES, "對", "primary"), opt(AGAIN, "不對，重新指"), opt(LIST, "改用「從清單選」")]
# 一個點有好幾種可能（0.5.0 §2.1）。選項的文字由 rules.offer 產生
SET_FOUND = "找到{what}，找得對嗎？\n{items}"
SET_UNSURE = "有幾種可能，你要哪一種？\n{items}"
SET_MORE = [opt("also", "再點一個也要的"), opt("not", "點一個不要的"), opt(AGAIN, "不對，重新指"), opt(LIST, "改用「從清單選」"),
            opt("return", "回到剛才的選項")]
ASK_SET_MORE = "哪裡不對？"
ASK_ALSO = "請在畫面上點另一個也要的項目。"
ASK_NOT = "請在畫面上點一個不要的項目。"
SET_NONE = "這樣就找不到同一種的項目了，先回到剛才的選項。"
SET_LEFT = {"group": "有 {n} 個讀不到是哪一組，沒有列進來。",
            "missing": "有 {n} 列認不出要按哪一個，沒有列進來。",
            "hidden": "有 {n} 個目前看不見（可能收合起來了），沒有列進來。"}
SET_LOST = "清單讀不到了：{reason}。請再點一次項目。"
SET_CHANGED = "改用你指的這一個，找到{what}。"
ASK_SET_SAVE = "以後都用這份清單嗎？"
ASK_PICK_MODE = "執行時要怎麼選項目？"
PICK_OPTIONS = [opt(PICK_ASK, "每次列出來讓我打勾", "primary"), opt(PICK_ALL, "全部自動做")]
BACK_ALREADY = "目前已經在起點頁，可以繼續下一輪。"
BACK_TEST_OK = "我試了一次「回上一頁」，成功回到起點頁了。"
BACK_TEST_FAILED = "我試了一次「回上一頁」，沒有回到起點頁。請選執行時要怎麼回去："
BACK_HOW_OPTIONS = [
    opt(BACK_AUTO, "自動（先試上一頁，不對就重跑回起點頁）", "primary"),
    opt(BACK_REPLAY, "重開並重跑迴圈前的步驟"),
    opt(BACK_REOPEN, "直接重開起點頁"),
    opt(BACK_BACK, "只按上一頁"),
]
REPOINT_INTRO = "請重新指定「{title}」要操作的目標。"
REPOINT_SAVED = "已更新「{title}」的目標為「{name}」並存檔。"
REPOINT_CANCELLED = "已取消重新指定。"

ASK_EDIT = "要怎麼改？"
EDIT_OPTIONS = [opt(AFTER, "在某一步之後加"), opt(CHANGE, "改某一步"), opt(REMOVE, "刪某一步", "danger"),
                opt(BACK, "回到最後面繼續加", "primary")]
ASK_WHICH = "哪一步？"
READY_AFTER = "請先把畫面操作到「{title}」做完的樣子，好了按「好了」。"
READY_OPTIONS = [opt(DONE, "好了", "primary")]
REMOVED = "已經刪掉「{title}」。"
NO_STEPS = "目前沒有可以改的步驟。"

FLOW_READY = "流程建好了，一共 {n} 步：\n{lines}"
READY_OPTIONS_FINAL = [opt(SAVE, "存檔", "primary"), opt(TRY, "先跑一次看看"), opt(MORE, "繼續加步驟")]
SAVED_FLOW = "已經存好「{name}」。"
SAVE_FAILED = "還不能存檔：{reason}"
ASK_DRAFT = "要存成草稿嗎？"
DRAFT_SUFFIX = "（草稿）"
DRAFT_SAVED = "已經存成草稿「{name}」。"
DRAFT_FAILED = "草稿沒有存成功：{reason}"
ASK_TRY_VALUES = "這次要用什麼值跑？"
TRY_EXCEL_FAILED = "讀不到流程設定的 Excel 檔：{reason}。請改貼上要跑的資料。"
ASK_TRY_PASTE = "貼上要跑的資料（從 Excel 複製多列，第一列是標題）。"

# ---------- 執行 ----------
PROGRESS = "第 {row}／{rows} 列：{title}"
PROGRESS_ITEM = "第 {row}／{rows} 個項目：{title}"
PROGRESS_ONE = "正在做：{title}"
ASK_DO = "下一步：{title}。要做嗎？"
DO_OPTIONS = [opt(DO, "做這一步", "primary"), opt(SKIP, "略過"), opt(SELF, "我自己做")]
ASK_SELF = "請你自己做「{title}」，做完按「我做完了」。"
ASK_MANUAL_STEP = "請你自己做：{text}。做完按「我做完了」。"
ASK_SAVES = "「{title}」會改資料，請你自己確認後按下去，按完告訴我。"
SAVES_OPTIONS = [opt(DONE, "我按好了", "primary"), opt(STOP, "不要按，結束", "danger")]
ASK_DRIFT_ONE = "「{name}」好像變了，是框起來的這個嗎？"
DRIFT_OPTIONS = [opt(YES, "對", "primary"), opt(NO, "不是，我指給你看")]
ASK_DRIFT_END = "這些元素的線索變了：{names}。要送審更新字典嗎？"
DRIFT_END_OPTIONS = [opt(YES, "送審", "primary"), opt(NO, "先不要")]
PROPOSED = "已經把「{name}」的新線索送審。"
ASK_CLEAR = "這一步會清空「{book} / {sheet}」的 {range} 內容（格式保留），確定嗎？"
CLEAR_OPTIONS = [opt(YES, "清空並寫入", "danger"), opt(NO, "這次不寫")]
CHECK_TITLE = "檢查點：{title}"
CHECK_FAILED = "檢查沒過，要繼續、重跑這一列，還是停止？"
CHECK_FAIL_OPTIONS = [opt(CONTINUE, "繼續"), opt(RERUN, "重跑這一列", "primary"), opt(STOP, "停止", "danger")]
CHECK_STOPPED = "檢查沒過，流程停下來了。"
ROW_DONE = "第 {row} 列完成"
ITEM_DONE = "第 {row} 個項目完成"
ASK_PICK_ITEMS = "畫面上找到 {n} 個項目，請勾選這次要做的項目："
NO_LOOP_ITEMS = "畫面上沒有找到符合的項目，略過這個迴圈。"
ITEM_MISSING = "畫面上已經找不到「{label}」，略過這個項目。"
DONE_TEXT = "完成，產出 {n} 個檔案。"
DONE_NO_FILES = "完成。"
STOPPED = "已經停止。做過的動作不會回復。"
EMPTY_FILE = "下載的檔案是空的"
NO_FILE = "沒有找到下載的檔案"

ERROR_TEXT = {
    "not_found": "找不到「{name}」，畫面可能改版了。",
    "ambiguous": "畫面上有不只一個像「{name}」的東西，分不出是哪個。",
    "timeout": "等「{name}」太久了，畫面一直沒有反應。",
    "error": "「{title}」做不下去：{detail}",
}
RERUN_LABEL = "重開並重跑到第 {n} 步"
ERROR_OPTIONS_TAIL = [opt(RETRY, "再試一次"), opt(RERUN_TO, "重跑到別的步驟"), opt(POINT, "指給我看"),
                      opt(SELF, "我自己做這一步"), opt(SKIP, "略過這一步"), opt(STOP, "停止", "danger")]
RESET_FAILED = "重開沒有成功：{detail}。請確認系統還開著、網路正常，再選一次。"
ASK_PROPOSE = "要把新線索送審嗎？送審後由負責人核准才會更新字典；這次執行先用新的。"
PROPOSE_OPTIONS = [opt(YES, "送審", "primary"), opt(NO, "只用這一次")]
FLOW_UPDATED = "流程的修改已經存好。"

# ---------- 回答檢查 ----------
BAD_MESSAGE = "這則已經回答過了，請回答最新的問題。"
BAD_OPTION = "請從選項裡選一個。"
BAD_TEXT = "請輸入內容。"
BAD_REQUIRED = "「{label}」一定要填。"
BAD_PATTERN = "「{label}」的格式不對。"
BAD_CHOICE = "「{label}」請從清單選。"
BAD_STEP = "請指定要重跑到哪一步。"
NOT_WAITING = "現在沒有要回答的問題。"
