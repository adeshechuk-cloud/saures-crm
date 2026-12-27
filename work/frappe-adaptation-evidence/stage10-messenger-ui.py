"""Browser regression for the existing composer with synthetic responses and no network."""
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    root = Path(__file__).resolve().parents[2]
    js = root / "SAURES-CRM-frappe/app/saures_crm/saures_crm/public/js/messengers.js"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(service_workers="block")
        page.route("**/*", lambda route: route.fulfill(body="<html><body></body></html>", content_type="text/html")
                   if route.request.url == "http://127.0.0.1/" else route.abort())
        page.goto("http://127.0.0.1/")
        page.add_script_tag(path=js)
        page.evaluate("""async () => {
            const el=(tag,text,cls)=>{
                const e=document.createElement(tag);
                if(text!==undefined)e.textContent=text;
                if(cls)e.className=cls;
                return e;
            };
            const append=(p,...children)=>{p.append(...children);return p;};
            const button=(label,fn,cls)=>{
                const b=el('button',label,cls);
                b.addEventListener('click',fn);
                return b;
            };
            const input=()=>append(el('label'),el('input'));
            const calls=window.calls=[];
            const request=async (method,args)=>{
                const key=method.split('.').at(-1);
                if(key==='dialogs')return [{name:'D',account:'A',title:'Test',channel:'Telegram',send_scope:'a'.repeat(64)}];
                if(key==='accounts'){
                    if(calls.length===5)throw Error('network');
                    return [{name:'A',enabled:1,verified:1}];
                }
                if(key==='thread')return [{name:'in',external_id:1,body:'Hello',direction:'in'}];
                if(key==='send'){
                    calls.push(args);
                    if(calls.length===1)throw Error('network');
                    if(calls.length===2)return null;
                    if(calls.length===4)return {name:'msg',status:'Ошибка отправки'};
                    return {name:'msg',status:'Принято провайдером'};
                }
            };
            await messengerUI({request,el,append,button,link:()=>el('a'),requestId:()=>crypto.randomUUID(),
                input,list:document.body}).open('D');
        }""")
        editor = page.locator("textarea")
        send = page.locator(".sc-primary")
        warning = page.get_by_role("alert")
        editor.fill("Test")
        send.evaluate("button => {button.click();button.click()}")
        warning.wait_for()
        assert page.evaluate("calls.length") == 1
        assert warning.is_visible() and not editor.is_editable()
        assert page.locator("[type=file]").is_disabled()
        page.get_by_role("button", name="Ответить").click()
        send.click()
        page.wait_for_function("calls.length===2")
        assert warning.is_visible() and not editor.is_editable()
        send.click()
        warning.wait_for(state="hidden")
        assert not warning.is_visible() and editor.is_editable() and not editor.input_value()
        assert page.evaluate("calls.slice(0,3).every(x=>x.operation===calls[0].operation && !x.reply)")
        editor.fill("Again")
        send.click()
        page.wait_for_function("calls.length===4 && !document.querySelector('textarea').readOnly")
        assert editor.input_value() == "Again" and editor.is_editable()
        send.click()
        editor.wait_for(state="hidden")
        assert not editor.is_visible() and not editor.input_value()
        assert "Принято провайдером" in page.get_by_role("status").inner_text()
        assert page.evaluate("new Set(calls.map(x=>x.operation)).size") == 3
        browser.close()
    print("PASS: double click, lost response, malformed response, explicit rejection, history refresh failure")


if __name__ == "__main__":
    main()
