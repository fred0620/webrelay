"""「指給我看」與元素命名：建立精靈與修復共用。

流程：point 訊息（驅動 watch_user 錄到使用者點的元素）→ 高亮＋畫框 →「是這個嗎？」
（對／不是，重新指／從清單選）→ 確認後依線索找字典裡有沒有同一個元素：有就重用名稱，
沒有就請使用者取名並寫進字典。
"""
from __future__ import annotations

from ..contracts.driver import ScannedElement, UserAction
from ..contracts.model import Context, Element
from . import text as T
from .util import now_iso, same_cues


class PointingMixin:
    def _scan_options(self) -> tuple[list, list[ScannedElement]]:
        try:
            found = [e for e in self.driver.scan() if e.label or e.cues.text or e.cues.id]
        except Exception:
            found = []
        options = [T.opt(f"e{i}", f"{e.label or e.cues.text or e.kind}（{T.KIND_WORDS.get(e.kind, e.kind)}）")
                   for i, e in enumerate(found, start=1)]
        return options, found

    def choose_from_scan(self, step: str | None = None) -> ScannedElement | None:
        options, found = self._scan_options()
        if not found:
            self.say(T.EMPTY_SCAN, step=step)
            return None
        picked = self.choose(T.ASK_FROM_LIST, options + [T.opt(T.CANCEL, "取消")], step=step)
        if picked == T.CANCEL:
            return None
        return found[int(picked[1:]) - 1]

    def _highlight(self, el: ScannedElement | None, on: bool) -> None:
        """高亮（網頁驅動會順便把元素捲進畫面，所以要先高亮再取 screen_box）。記住亮著的元素以便關掉。"""
        if el is None or not el.ref:
            return
        try:
            self.driver.highlight(el.ref, on)
        except Exception:
            pass   # 高亮只是輔助，失敗不影響流程
        self._lit = el if on else None

    def unlight(self) -> None:
        lit = getattr(self, "_lit", None)
        if lit is not None:
            self._highlight(lit, False)

    def _refind(self, el: ScannedElement) -> ScannedElement | None:
        """錄到的元素沒有 ref（點完就換頁）：用線索重新找；找不到回 None。"""
        try:
            return self.driver.locate(el.cues, el.context, timeout=3).element
        except Exception:
            return None

    def pick_element(self, word_key: str = "any", step: str | None = None) -> ScannedElement | None:
        """請使用者指出一個元素。取消回 None。"""
        word = T.KIND_WORDS.get(word_key, word_key)
        el: ScannedElement | None = None
        while True:
            if el is None:
                got = self.ask_point(T.ASK_POINT.format(word=word), step=step)
                if isinstance(got, UserAction):
                    el = got.element
                elif got.option == T.LIST:
                    el = self.choose_from_scan(step)
                    if el is None:
                        continue
                else:
                    return None
            if not el.ref:
                found = self._refind(el)
                if found is None:
                    self.say(T.PAGE_CHANGED.format(label=el.label or el.cues.text or el.kind), step=step)
                    return el
                el = found
            self._highlight(el, True)
            self.mark_element(el, text=el.label or None)
            reply = self.choose(T.ASK_IS_THIS.format(label=el.label or el.cues.text or el.kind, word=word),
                                T.IS_THIS_OPTIONS, step=step)
            self._highlight(el, False)
            if reply == T.YES:
                return el
            if reply == T.LIST:
                el = self.choose_from_scan(step)
            else:
                el = None
                self.set_marks([])

    def _context_for(self, el: ScannedElement) -> Context:
        ctx = el.context
        if ctx and (ctx.url or ctx.tcode or ctx.window or ctx.frame):
            return ctx
        start = self.flow.start
        return Context(url=start.url, tcode=start.tcode)

    def known_name(self, el: ScannedElement) -> str | None:
        system = self.flow.system
        for name, known in self.engine.store.dictionary().items():
            if known.system == system and same_cues(known.cues, el.cues):
                return name
        return None

    def name_element(self, el: ScannedElement, step: str | None = None) -> str:
        """字典裡已有相同線索的元素就重用名稱；沒有就請使用者取名並寫進字典。"""
        existing = self.known_name(el)
        if existing:
            self.say(T.REUSED.format(name=existing), step=step)
            return existing
        dictionary = self.engine.store.dictionary()

        def check(ans):
            name = (ans.text or "").strip() or (el.label or "")
            return T.NAME_TAKEN.format(name=name) if name in dictionary else None
        name = self.ask_text(T.ASK_ELEMENT_NAME, default=el.label or None, validate=check, step=step)
        element = Element(system=self.flow.system, kind=el.kind, cues=el.cues, context=self._context_for(el),
                          updated_at=now_iso(), updated_by=self.engine.user or None)
        self.engine.store.save_element(name, element)
        self.toast(T.SAVED_ELEMENT.format(name=name))
        return name
