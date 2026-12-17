"""第 1 部分：流程模型。

- store     FileStore：流程、元素字典、待審更新、執行紀錄的本機 JSON 倉庫（實作 FlowStore）
- validate  存檔前的流程驗證（給人看的中文錯誤）
- ids       流程 id 與步驟 id
- derive    執行前表單、流程圖、步驟狀態
- paste     從 Excel 貼上的多列資料解析與檢查
"""
from .derive import chart_spec, form_spec, step_states
from .ids import new_flow_id, new_step_id
from .paste import parse_paste, read_excel_rows, validate_rows
from .store import FileStore
from .validate import validate, validate_problems

__all__ = ["FileStore", "chart_spec", "form_spec", "new_flow_id", "new_step_id", "parse_paste",
           "read_excel_rows", "step_states", "validate", "validate_problems", "validate_rows"]
