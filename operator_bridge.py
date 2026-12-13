"""Single-operator loopback companion. Never use this as an Internet-facing server."""
import argparse,copy,hashlib,json,os,re,shutil,subprocess,sys,tempfile,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
from urllib.parse import quote
import daily,demo_day,room_link
from roster_readonly import require,Blocked,validate_sheet
from model_view import build_view
HERE=Path(__file__).resolve().parent
SCOPE="sheets:spreadsheet:readonly"

def lark_get(cli,path,params=None):
    args=[cli,"api","GET",path,"--as","user","--format","json"]
    if params:
        args+=["--params",json.dumps(params,separators=(",",":"))]
    shot=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        timeout=22,check=False)
    require(shot.returncode==0 and len(shot.stdout)<=10*1024*1024,"LARK_READ_FAILED")
    envelope=json.loads(shot.stdout)
    require(envelope.get("ok") is True and envelope.get("identity")=="user","LARK_USER_REQUIRED")
    return envelope["data"]

def lark_sheet(spec,cli,book):
    validate_sheet(spec)
    require(re.fullmatch(r"[A-Za-z0-9_-]{8,128}",book or "") and
            hashlib.sha256(book.encode()).hexdigest()==spec["book_sha256"],"BOOK_ID_MISMATCH")
    tab=spec["sheet_id"]
    sheet=lark_get(cli,f"/open-apis/sheets/v3/spreadsheets/{book}/sheets/{tab}")["sheet"]
    require(sheet.get("sheet_id")==tab and sheet.get("title")==spec["title"] and
            not sheet.get("hidden"),"UNEXPECTED_SHEET")
    area=tab+"!"+spec["range"]
    data=lark_get(cli,f"/open-apis/sheets/v2/spreadsheets/{book}/values/"+quote(area,safe="!:"),
                  {"valueRenderOption":"FormattedValue","dateTimeRenderOption":"FormattedString"})
    v=data["valueRange"]
    revision=v.get("revision",data.get("revision"))
    require(data.get("spreadsheetToken")==book and v.get("range")==area and
            v.get("majorDimension","ROWS")=="ROWS" and revision==data.get("revision",revision),
            "UNEXPECTED_REPLY_RANGE")
    return {**{k:spec[k] for k in ("book_sha256","sheet_id","title","range")},
            "values":v["values"],"revision":revision,"source":"feishu_get"}

def authorize_plan(config):
    cfg=daily.text_json(config)
    require(cfg["mode"] in ("historical","authorized_observations") and cfg["write_allowed"] is False
            and len(cfg["rooms"])==1 and cfg["version"]==1,"PILOT_SCOPE")
    spec=cfg["rooms"][0]
    doc=daily.text_json(daily.checked_path(config.parent,spec["input"]))
    b,_=room_link.binding_gate(doc)
    require(doc["mode"]==cfg["mode"] and daily.digest(b)==spec["approved_binding"],"RECONFIRM_BINDING")
    validate_sheet(b["sheet"])
    return spec["approved_binding"]

def execute(config,state,pin,reader=None):
    require(authorize_plan(config)==pin,"RECONFIRM_BINDING")
    def read_approved(sheet):
        require(reader is not None and authorize_plan(config)==pin,"RECONFIRM_BINDING")
        return reader(sheet)
    entries,mode=daily.resolve(config,online=reader is not None,reader=read_approved,expected_pin=pin)
    require(len(entries)==1 and entries[0]["approved_binding"]==pin,"RECONFIRM_BINDING")
    db=daily.ledger(state)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            data=daily.evaluate(db,entries,mode)
            return projection(data)
    finally:
        db.close()

def projection(data):
    view=build_view(data)
    g=data["rooms"][0]
    view["workflow"]={"revisions":len(g["roster"]["changes"]),"sessions":len(g["sessions"]),
        "read":g["source"]["roster_source"]=="feishu_get","changes_pending":len(g["roster"]["recent"]),
        "mock_cells":sum(x["written"] for x in g["receipts"]),
        "mock_repeat":sum(x["written"] for x in g["second_pass"])}
    return view

def issues_only(view):
    return {"schema_version":1,"mode":view["mode"],"write_allowed":False,"live":False,
            "shifts":[{"ordinal":r["ordinal"],"review":r["review"]} for r in view["shifts"]]}

def demo():
    return projection(demo_day.rehearsal()[0])

def json_for_html(data):
    return json.dumps(data,ensure_ascii=False,allow_nan=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")

class Pilot:
    def __init__(self,config=None,state=None,reader=None,archive=None):
        self.config,self.state,self.reader,self.archive=config,state,reader,archive
        self.pin=authorize_plan(config) if config else None
        self.latest=None
        if config:require(state is not None,"STATE_REQUIRED")

    def page(self,offline=False):
        init={"offline":offline,"archive":self.archive,"sample":demo() if offline else None,
              "configured":bool(self.config) and not offline}
        return (HERE/"operator.html.in").read_text().replace("__INITIAL__",json_for_html(init)).encode()

    def call(self,action):
        if action=="demo":return demo()
        if action=="read":
            self.latest=None
            require(self.config is not None,"MISSING_MAPPING")
            self.latest=execute(self.config,self.state,self.pin,self.reader)
            return self.latest
        if action=="issues":
            require(self.latest is not None,"READ_FIRST")
            return issues_only(self.latest)
        raise Blocked("UNKNOWN_ACTION")

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def respond(self,status,body,mime="application/json"):
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)
    def local(self):
        return self.headers.get_all("Host")==[self.server.authority]
    def do_GET(self):
        if not self.local():return self.respond(403,b'{}')
        if self.path=="/":return self.respond(200,self.server.pilot.page(),"text/html")
        return self.respond(404,b'{}')
    def do_POST(self):
        if not self.local() or self.headers.get("Origin")!="http://"+self.server.authority or self.headers.get("X-Pilot")!="read-only":
            return self.respond(403,b'{}')
        if self.headers.get("Content-Length")!="0" or self.headers.get("Transfer-Encoding"):
            return self.respond(400,b'{}')
        if self.path not in ("/api/demo","/api/read","/api/issues"):return self.respond(404,b'{}')
        try:
            data=self.server.pilot.call(self.path[5:])
            reply=json.dumps(data,allow_nan=False).encode()
        except Exception as exc:
            code=str(exc) if isinstance(exc,Blocked) and str(exc) in {
              "READ_FIRST","MISSING_MAPPING","RECONFIRM_BINDING","LARK_READ_FAILED","STALE_BATCH",
              "SCOPE_CHANGED_RESET_REQUIRED","UNEXPECTED_SHEET","BOOK_ID_MISMATCH","FEISHU_API_DENIED"} else "CHECK_SOURCE"
            return self.respond(409,json.dumps({"error":code}).encode())
        return self.respond(200,reply)

class Local(HTTPServer):
    def __init__(self,pilot,port=0):
        super().__init__(("127.0.0.1",port),Handler)
        self.pilot=pilot
        self.authority="127.0.0.1:"+str(self.server_port)
    def handle_error(self,*args):pass
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(6)
        return sock,addr

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("--port",type=int,default=8768)
    p.add_argument("--config",type=Path)
    p.add_argument("--state",type=Path)
    p.add_argument("--standalone",type=Path)
    p.add_argument("--open",action="store_true")
    q=p.add_mutually_exclusive_group()
    q.add_argument("--lark",action="store_true")
    q.add_argument("--feishu-read",action="store_true")
    p.add_argument("--login",action="store_true")
    a=p.parse_args()
    if a.login and not a.lark:p.error("Use --login only with --lark.")
    if a.standalone:
        require(not any([a.config,a.login,a.lark,a.feishu_read,a.state]),"DEMO_ONLY")
        with a.standalone.open("xb") as f:f.write(Pilot().page(True))
        return
    reader=None
    if a.lark or a.feishu_read:
        require(a.config and a.state,"PRIVATE_CONFIG_REQUIRED")
        authorize_plan(a.config)
        if a.lark:
            cli=shutil.which("lark-cli")
            require(cli,"INSTALL_OFFICIAL_LARK_CLI")
            if a.login:
                require(sys.stdin.isatty() and sys.stdout.isatty(),"OWNER_TERMINAL_REQUIRED")
                require(subprocess.run([cli,"auth","login","--scope",SCOPE]).returncode==0,"LOGIN_FAILED")
            reader=lambda s:lark_sheet(s,cli,os.getenv("FS_ROSTER_BOOK",""))
        else:reader=daily.fetch_sheet
    with Local(Pilot(a.config,a.state,reader),a.port) as server:
        url="http://"+server.authority+"/"
        print(url,flush=True)
        if a.open:
            import webbrowser
            webbrowser.open(url)
        server.serve_forever()

if __name__=="__main__":
    try:main()
    except KeyboardInterrupt:pass
    except Exception:sys.exit("Operator pilot stopped. Check approved local configuration, CLI and port.")
