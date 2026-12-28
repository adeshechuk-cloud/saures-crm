"""Read-only browser QA against local synthetic fixtures. Arguments are the path to qa-users.json and live or the isolated frontend directory."""
from urllib.parse import urlsplit
from importlib.metadata import version
from pathlib import Path
import re, json, sys
from playwright.sync_api import sync_playwright,expect
BASE="http://127.0.0.1:18800"
external=set()
def account(browser):
    user=next(u for u in json.loads(Path(sys.argv[1]).read_text()) if u["role"]=="Sales User")
    ctx=browser.new_context(base_url=BASE,locale="ru-RU",service_workers="block")
    ctx.set_default_timeout(90000)
    def guard(route):
        if urlsplit(route.request.url).netloc=="127.0.0.1:18800":
            route.continue_()
        else:
            external.add("external")
            route.abort()
    ctx.route("**/*",guard)
    def socket(ws):
        if urlsplit(ws.url).netloc=="127.0.0.1:18800":
            ws.connect_to_server()
        else:
            external.add("external")
            ws.close()
    ctx.route_web_socket("**/*",socket)
    assert ctx.request.post("/api/method/login",form={"usr":user["email"],"pwd":user["password"]},max_redirects=0).ok
    assert ctx.request.get("/api/method/frappe.auth.get_logged_user").json()["message"]==user["email"]
    return ctx
def preview(ctx, assets):
    def frontend(route):
        path=urlsplit(route.request.url).path.split('/frontend/',1)[-1]
        file=(assets/path).resolve()
        if assets in file.parents and file.is_file():
            route.fulfill(path=file)
        else:
            route.abort()
    def page_html(route):
        reply=route.fetch(timeout=90000,max_redirects=0)
        html=(assets/'index.html').read_text().split('</head>')[0]+'</head>'+reply.text().split('</head>',1)[1]
        route.fulfill(response=reply,body=html)
    ctx.route('http://127.0.0.1:18800/assets/crm/frontend/**',frontend)
    ctx.route(re.compile(r'^http://127\.0\.0\.1:18800/crm(?:[/?].*)?$'),page_html)
errors=[]
failures=[]
def record(ctx,kind,num):
    name=f"CRM-{kind}-2026-{num:05}"
    reply=ctx.request.get(f"/api/resource/CRM {kind.title()}/{name}",max_redirects=0)
    if not reply.ok:
        print("HTTP",name,reply.status)
        return {}
    row=reply.json()["data"]
    print(name,{k:row.get(k) for k in ("converted","status","organization","custom_saures_project","lead_name")})
    return row
def verify(name, condition):
    print("PASS" if condition else "FAIL",name)
    if not condition:
        failures.append(name)
def inspect(page,row):
    is_lead="lead_name" in row
    route=("leads" if is_lead else "deals")+"/"+row["name"]
    page.goto("/crm/"+route,wait_until="domcontentloaded")
    expect(page.get_by_role("tab").first).to_be_visible(timeout=60000)
    page.wait_for_timeout(900)
    print(page.viewport_size["width"],page.title())
    width=page.viewport_size["width"]
    label=f"{row['name']} {width}"
    header=page.locator("#app-header").inner_text()
    if is_lead:
        action=page.get_by_role("button",name=re.compile("^Преобразовать( в сделку)?$|^Convert( to Deal)?$"))
        active=not row["converted"]
        verify(label+" action",action.count()==int(active) and (not active or action.is_enabled()))
        if active:
            action.click()
            dialog=page.get_by_role("dialog")
            expect(dialog).to_be_visible()
            verify(label+" modal","Преобразовать в сделку" in dialog.inner_text())
            page.keyboard.press("Escape")
            expect(dialog).to_be_hidden()
        if width==1440:
            page.keyboard.press("Control+k")
            field=page.locator(".crm-command-palette input")
            field.fill("Создать сделку")
            page.wait_for_timeout(650)
            options=page.locator(".crm-command-palette-list").inner_text()
            print("COMMAND",options[:120])
            verify(label+" command",("Создать сделку" in options.splitlines())==active)
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
    else:
        expected=row.get("custom_saures_project") or row.get("organization") or row["name"]
        verify(label+" header",expected in header and page.title().startswith(expected+" · "))
        verify(label+" overflow",page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        print("HEADER",header.splitlines()[:3])
def main():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="chrome",headless=True)
        ctx=account(browser)
        ctx.set_default_timeout(45000)
        print("CHROME",browser.version,"PLAYWRIGHT",version("playwright"))
        if sys.argv[2]!="live":
            assets=Path(sys.argv[2]).resolve()
            preview(ctx,assets)
            print("ISOLATED",assets.name)
        page=ctx.new_page()
        page.on("pageerror",lambda e:errors.append(type(e).__name__))
        leads=[record(ctx,"LEAD",n) for n in (6,7)]
        deals=[record(ctx,"DEAL",n) for n in (1,6,7)]
        assert all(leads+deals)
        assert leads[0]["converted"] and not leads[1]["converted"]
        assert deals[-1]["custom_saures_project"] and not deals[-1].get("organization")
        for width in (1440,390):
            page.set_viewport_size({"width":width,"height":900})
            for row in leads+deals:
                if row:
                    try:
                        inspect(page,row)
                    except Exception as exc:
                        print("BLOCKED",row["name"],width,type(exc).__name__,str(exc).splitlines()[0][:130])
                        failures.append(row["name"])
        page.set_viewport_size({"width":1440,"height":900})
        def capture(response):
            if "crm.api.doc.get_data" in response.url and response.ok:
                data=response.json()["message"]
                if data.get("view_type")=="kanban":
                    print("KANBAN TITLE",data.get("title_field"))
        page.on("response",capture)
        page.goto("/crm/deals/view/kanban")
        board=page.locator('[data-name="CRM-DEAL-2026-00007"]')
        expect(board).to_be_visible(timeout=60000)
        print("BOARD",board.inner_text(),board.locator("a").first.get_attribute("aria-label"))
        title=deals[-1]["custom_saures_project"]
        verify("kanban title",board.inner_text().splitlines()[0]==title and "Без названия" not in board.inner_text())
        verify("kanban accessible name",board.locator("a").first.get_attribute("aria-label")==title)
        print("PROJECT OCCURRENCES",board.inner_text().count(title))
        if sys.argv[2]=="live":
            verify("kanban project once",board.inner_text().count(title)==1)
        fallback=page.locator('[data-name="CRM-DEAL-2026-00001"]')
        verify("kanban no project",fallback.inner_text().splitlines()[0]==deals[0]["name"])
        org_card=page.locator('[data-name="CRM-DEAL-2026-00006"]')
        expected=deals[1]["organization"] if sys.argv[2]!="live" else deals[1]["custom_saures_project"]
        verify("kanban organization project",expected in org_card.inner_text().splitlines()[:2])
        print("BOARD FIELDS",org_card.inner_text().splitlines()[:6])
        board.locator("a").first.click(force=True)
        expect(page.get_by_role("tab").first).to_be_visible()
        expect(page.locator("#app-header")).to_contain_text(title,timeout=45000)
        verify("kanban destination",title in page.locator("#app-header").inner_text())
        verify("kanban navigation",deals[-1]["name"] in page.url)
        print("CHECKS FAILURES",len(failures))
        print("ERRORS",errors,"EXTERNAL",len(external))
        page.wait_for_timeout(1200)
        ctx.close()
        browser.close()
        sys.exit(bool(errors or failures or external))
if __name__=="__main__":
    try:
        main()
    except Exception as error:
        print("BLOCKED",type(error).__name__,str(error).splitlines()[0][:120])
        sys.exit(1)
