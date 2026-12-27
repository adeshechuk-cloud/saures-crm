"""Serve only the synthetic stage 8 test responses and the checkout's CRM assets."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json,mimetypes,sys
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

root=Path(sys.argv[1]).resolve()
public=Path(__file__).resolve().parents[2]/"SAURES-CRM-frappe"/"app"/"saures_crm"/"saures_crm"/"public"
host="127.0.0.1:18813"
page=(root/"page.html").read_bytes()
samples=(root/"samples.json").read_bytes()
data=json.loads((root/"responses.json").read_bytes())
if len(data["download"])!=40 or len(data["preview_attachment"])!=16 or len(data["thread"])!=2:
    raise ValueError("Expected two synthetic dialogs with 40 attachments")
index=b"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>SAURES</title>
<button id="start">Check MAX and Telegram</button><button id="play" hidden>Play</button>
<p id="summary"></p><pre id="result"></pre>
<iframe id="crm" title="CRM" width="100%" height="650"></iframe>
<script src="/matrix.js"></script></html>"""

class Server(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def output(self,body,mime="text/plain",status=200):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self' blob: data:; connect-src 'self'; frame-src 'self'; object-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'self'; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)
    def valid(self):return self.headers.get("Host")==host
    def do_GET(self):
        if not self.valid():return self.output(b"invalid",status=403)
        if self.path in ("/","/?security"):return self.output(index,"text/html; charset=utf-8")
        if self.path=="/matrix.js":return self.output(Path(__file__).with_suffix(".js").read_bytes(),"application/javascript")
        if self.path=="/samples":return self.output(samples,"application/json")
        p=urlsplit(self.path)
        if p.path=="/saures" and parse_qs(p.query).get("tab")==["messengers"]:
            return self.output(page,"text/html; charset=utf-8")
        if p.path in ["/assets/saures_crm/"+key for key in ("js/messengers.js","js/pipelines.js","js/counterparties.js","css/counterparties.css","images/saures-square.webp")]:
            return self.output((public/p.path.split('/assets/saures_crm/')[1]).read_bytes(),mimetypes.guess_type(p.path)[0])
        return self.output(b"not found",status=404)
    def do_POST(self):
        if not self.valid() or self.headers.get("Origin")!="http://"+host:return self.output(b"invalid",status=403)
        if self.path not in ["/api/method/saures_crm.messenger."+name for name in ("accounts","dialogs","thread","preview_attachment","download")]:
            return self.output(b"invalid",status=403)
        length=int(self.headers.get("Content-Length","0"))
        if length>2048:return self.output(b"large",status=413)
        try:
            self.proxy(self.rfile.read(length))
        except (ValueError,TypeError,KeyError):
            self.output(b"invalid",status=400)
    def proxy(self,body):
        method=self.path.split('.')[-1]
        args=json.loads(body)
        result=data[method]
        if method not in ('accounts','dialogs'):
            key=args['name']
            if method=='preview_attachment':key+=':'+str(args['page'])
            if key not in result:return self.output(b"invalid",status=403)
            result=result[key]
        self.output(json.dumps({"message":result}).encode(),"application/json")
ThreadingHTTPServer(("127.0.0.1",18813),Server).serve_forever()
