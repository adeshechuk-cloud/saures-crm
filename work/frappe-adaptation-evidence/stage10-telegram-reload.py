"""Offline browser test, including real navigation and a simulated durable server."""
import json
from pathlib import Path
from uuid import UUID

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "SAURES-CRM-frappe/app/saures_crm/saures_crm/public/js/messengers.js"
URL = "http://127.0.0.1/saures"
SCOPE = "a" * 64
APP = """
const el=(tag,text,cls)=>{
    const node=document.createElement(tag);
    if(text!==undefined)node.textContent=text;
    if(cls)node.className=cls;
    return node;
};
const append=(p,...children)=>{p.append(...children);return p;};
const button=(text,fn,cls)=>{
    const node=el('button',text,cls);
    node.addEventListener('click',fn);
    return node;
};
const request=async (method,args)=>{
    const response=await fetch('/api/method/'+method,{method:'POST',body:JSON.stringify(args||{})});
    if(!response.ok)throw Error();
    return (await response.json()).message;
};
messengerUI({request,el,append,button,link:()=>el('a'),requestId:()=>crypto.randomUUID(),
    input:()=>append(el('label'),el('input')),list:document.body}).open('D');
"""


def main():
    calls, accepted, records, outside = [], [], {}, []
    mode = "lost"

    def route(request_route):
        request = request_route.request
        if request.url == URL:
            return request_route.fulfill(content_type="text/html; charset=utf-8", body="<body><script>" + JS.read_text()
                                         + "\n" + APP + "</script></body>")
        if not request.url.startswith("http://127.0.0.1/api/method/saures_crm.messenger."):
            outside.append(request.url)
            return request_route.abort()
        method = request.url.split(".")[-1]
        args = request.post_data_json
        if method == "dialogs":
            data = [dict(name="D", account="A", title="Synthetic", channel="Telegram", send_scope=SCOPE)]
        elif method == "accounts":
            data = [dict(name="A", enabled=1, verified=1)]
        elif method == "thread":
            data = [dict(name="in", external_id=1, body="Synthetic", direction="in")]
        elif method == "send_status":
            assert set(args) == {"name", "operation"}
            data = records.get(args["operation"], {"status": "not_found"})
            if mode == "no-status":
                return request_route.abort()
        else:
            assert method == "send"
            key = args["operation"]
            assert str(UUID(key)) == key
            calls.append(key)
            if mode == "before":
                return request_route.abort()
            if key not in records:
                accepted.append(key)
                records[key] = {"name": "out", "status": "Принято провайдером"}
            data = records[key]
            if mode == "lost":
                return request_route.abort()
        request_route.fulfill(json={"message": data})

    def button(page, title):
        return page.get_by_role("button", name=title, exact=True)

    def verify_storage(page, value):
        assert page.evaluate("Object.entries(localStorage)") == [["saures:send:" + SCOPE, value]]
        assert page.evaluate("Object.entries(sessionStorage)") == []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(service_workers="block")
        context.route("**/*", route)
        page = context.new_page()
        page.goto(URL)
        box = page.locator("textarea")
        send = page.locator(".sc-primary")
        alert = page.get_by_role("alert")
        box.fill("Synthetic private text")
        page.locator("input[type=file]").set_input_files(
            dict(name="private-note.txt", mimeType="text/plain", buffer=b"private content"))
        send.click()
        alert.wait_for()
        assert len(calls) == len(accepted) == 1
        verify_storage(page, calls[0])
        page.reload()
        fresh = button(page, "Новое сообщение")
        fresh.wait_for()
        assert len(calls) == 1 and not box.is_editable() and not send.is_visible()
        assert not box.input_value()
        fresh.click()
        box.wait_for()
        assert box.is_editable() and page.evaluate("localStorage.length") == 0
        mode = "before"
        box.fill("Synthetic retry")
        send.click()
        alert.wait_for()
        assert len(calls) == 2 and len(accepted) == 1
        page.reload()
        button(page, "Повторить с тем же идентификатором").click()
        box.fill("Synthetic retry")
        mode = "ok"
        send.click()
        page.wait_for_function("localStorage.length===0")
        assert calls[1] == calls[2] and len(accepted) == 2
        for status in ("Отправляется", "Результат неизвестен"):
            records[calls[0]]["status"] = status
            page.evaluate("([key,value])=>localStorage.setItem(key,value)", ["saures:send:" + SCOPE, calls[0]])
            page.reload()
            button(page, "Проверить отправку").wait_for()
            assert status in alert.inner_text() and not box.is_editable() and not send.is_visible()
        mode = "no-status"
        page.reload()
        button(page, "Проверить отправку").wait_for()
        assert not box.is_editable() and len(calls) == 3
        page.evaluate("localStorage.setItem('saures:send:'+'a'.repeat(64),'invalid')")
        page.reload()
        alert.wait_for()
        assert not send.is_visible() and not box.is_editable()
        page.evaluate("localStorage.clear()")
        mode = "lost"
        page.reload()
        other = context.new_page()
        other.goto(URL)
        box.fill("Concurrent")
        other.locator("textarea").fill("Concurrent")
        send.click()
        other.locator(".sc-primary").click()
        other.get_by_role("alert").wait_for()
        assert len(calls) == 4 and len(accepted) == 3
        verify_storage(page, calls[-1])
        browser.close()
        assert not outside
    print("PASS reload, lost response, missing reservation, pending, unknown, storage, two tabs")


if __name__ == "__main__":
    main()
