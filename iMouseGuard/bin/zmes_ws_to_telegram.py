#!/usr/bin/env python3
import os, json, time, threading, requests, subprocess
from websocket import create_connection, WebSocketTimeoutException

ENV = "/opt1/iMouseGuard/env/prod.env"
def env(name, default=""):
    v = os.getenv(name)
    if v: return v
    try:
        for line in open(ENV):
            line=line.strip()
            if not line or line.startswith("#") or "=" not in line: continue
            k,val = line.split("=",1)
            if k.strip()==name: return val.strip()
    except Exception: pass
    return default

def tg_send(text):
    token=env("TELEGRAM_TOKEN"); chat=env("TELEGRAM_CHAT_ID"); thread=env("TELEGRAM_THREAD_ID")
    if not token or not chat: return
    data={"chat_id":chat,"text":text,"disable_web_page_preview":True}
    if thread: data["message_thread_id"]=int(thread)
    try: requests.post(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=10)
    except Exception: pass

def latest_event_id(mid=None):
    base=env("IMOUSE_API_BASE","http://10.0.2.2")
    try:
        url = f"{base}/api/events/index" + (f"/MonitorId:{mid}" if mid else "") + ".json?sort=Id&direction=desc&limit=1"
        arr = requests.get(url, timeout=5).json().get("events") or []
        ev = arr and (arr[0].get("Event") or arr[0].get("event") or arr[0]) or {}
        return str(ev.get("Id") or ev.get("id") or "")
    except Exception: return ""

def heartbeat(ws):
    while True:
        time.sleep(25)
        try: ws.sock.ping()
        except Exception: return

def extract(fields, d):
    for k in fields:
        if k in d and d[k] not in (None, ""): return d[k]
    return ""

def handle_item(item, kind):
    mid  = extract(["MonitorId","monitor","mid","Monitor","MonID","monid"], item)
    eid  = extract(["EventId","eid","eventid","Id","id"], item) or latest_event_id(mid or None)
    cause= extract(["Cause","cause","Notes","notes"], item)
    name = extract(["Name","MonitorName"], item)
    title = f"🐭 iMouse Alert\nMonitor: {mid or '?'}"
    if name: title += f" ({name})"
    basic = f"{title}\nEvent ID: {eid or '?'}\nBehavior: {kind}\nNotes: {cause or ''}"

    hook = env("HOOK_PATH","/opt1/iMouseGuard/bin/imouse_hook_alert.py")
    hook_ok = False
    if os.path.exists(hook) and eid and mid:
        try:
            res = subprocess.run([hook, str(eid), str(mid)],
                input=json.dumps({"behavior":kind,"notes":cause or ""}),
                text=True, timeout=12)
            hook_ok = (res.returncode == 0)
        except Exception:
            hook_ok = False

    # fallback if hook failed or missing
    if env("BASIC_ALERTS","0") == "1" or not hook_ok:
        tg_send(basic)

def connect_and_run(ws_url):
    ws = create_connection(ws_url, timeout=10)
    ws.settimeout(600)
    ws.send(json.dumps({"event":"auth","data":{"user":"","password":""}}))
    auth = json.loads(ws.recv())
    print("auth_reply", auth, flush=True)
    tg_send("iMouse Alert\nBehavior: ws_connected")

    monlist = env("WS_MON_LIST","")
    if monlist:
        try:
            intlist=",".join(["0"]*len(monlist.split(",")))
            ws.send(json.dumps({"event":"control","data":{"type":"filter","monlist":monlist,"intlist":intlist}}))
        except Exception: pass

    threading.Thread(target=heartbeat, args=(ws,), daemon=True).start()
    while True:
        try:
            raw = ws.recv()
        except WebSocketTimeoutException:
            print("idle_timeout", flush=True); continue
        except Exception as e:
            print("recv_error", e, flush=True); raise
        msg = None
        try: msg=json.loads(raw)
        except Exception: continue
        kind = msg.get("event") or msg.get("type") or ""
        if kind in ("alarm","event_start"):
            items = msg.get("events") if isinstance(msg.get("events"), list) else [msg.get("data") or {}]
            for it in items:
                if isinstance(it, dict): handle_item(it, kind)

def run():
    # list of URLs to try, in order, forever
    urls = []
    u = env("WS_URLS","").strip()
    if u:
        urls = [x.strip() for x in u.split(",") if x.strip()]
    else:
        urls = [env("WS_URL","ws://127.0.0.1:9001")]
    i = 0
    backoff = 2
    while True:
        ws_url = urls[i % len(urls)]
        print("ws_connect", ws_url, flush=True)
        try:
            connect_and_run(ws_url)
            backoff = 2  # reset if we ever exit cleanly
        except Exception as e:
            print("ws_error", e, flush=True)
            time.sleep(backoff)
            backoff = min(backoff*2, 60)
            i += 1  # try next URL next time

if __name__ == "__main__":
    run()
