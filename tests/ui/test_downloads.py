from playwright.sync_api import expect
from uihelpers import wait_until


def test_download_buttons(open_page, mock, screens):
    page = open_page()
    dialog = open_page("/?view=dialog", width=340, height=44)
    wait_until(lambda: len(mock.clients) >= 2)
    file = dict(id="file1", name="報告.pdf", manual=True, can_open=True)
    other = dict(id="file2", name="程式.exe", manual=False, can_open=False)
    mock.emit("state", {"id": "s", "kind": "run", "status": "running", "flow_name": "每週報告"})
    mock.emit("download", file)
    expect(dialog.get_by_text("已下載：報告.pdf")).to_be_visible()
    expect(dialog.get_by_role("button", name="停止", exact=False)).to_be_visible()
    screens(dialog, "downloads-bar", scale="css")
    mock.emit("message", {"id": "m1", "kind": "done", "role": "relay", "text": "下載完成",
                          "payload": {"files": [file, other], "outputs": [file["name"], other["name"]]}})
    mock.emit("state", {"id": "s", "kind": "run", "status": "done", "flow_name": "每週報告"})
    mock.emit("end", {})
    expect(page.get_by_text("你自己下載的")).to_be_visible()
    expect(page.get_by_role("button", name="開啟檔案")).to_have_count(1)
    expect(page.get_by_role("button", name="開啟資料夾")).to_have_count(2)
    for width in (400, 720):
        page.set_viewport_size({"width": width, "height": 520})
        if width == 720:
            page.get_by_role("button", name="展開寬版").click()
        screens(page, f"downloads-{width}", scale="css")
    dialog.set_viewport_size({"width": 420, "height": 220})
    screens(dialog, "downloads-dialog", scale="css")
    sent = []
    def opened(route):
        sent.append(route.request.post_data_json)
        route.fulfill(json={"ok": True})
    page.route("**/api/download/open", opened)
    page.get_by_role("button", name="開啟檔案").click()
    page.get_by_role("button", name="開啟資料夾").last.click()
    wait_until(lambda: len(sent) == 2)
    assert sent == [{"id": "file1", "folder": False}, {"id": "file2", "folder": True}]
