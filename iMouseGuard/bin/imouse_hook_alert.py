#!/usr/bin/env python3
import sys, os, json, time, re, urllib.parse, urllib.request
from urllib.parse import urljoin

ENV_FILES = ("/opt1/iMouseGuard/env/prod.env", "/opt/iMouseGuard/env/prod.env")

def _clean(v):
    if v is None: return ""
    v = str(v).strip()
    if (v.startswith("'") and v.endswith("'")) or (v.startswith('"') and v.endswith('"')):
        v = v[1:-1]
    return v.replace("\r","").replace("\n","").strip()

def get_env(name):
    v = os.getenv(name)
    if v: return _clean(v)
    for p in ENV_FILES:
        try:
            with open(p) as f:
                for line in f:
                    line=line.strip()
                    if not line or line.startswith("#") or "=" not in line: continue
                    k,val = line.split("=",1)
                    if k.strip().replace("export ","")==name:
                        return _clean(val)
        except Exception:
            pass
    return ""

def log_err(m): print(f"[HOOK] {m}", file=sys.stderr, flush=True)

def http_get_json(url, timeout=5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if r.status!=200:
                log_err(f"HTTP {r.status} {url}"); return None
            return json.loads(r.read().decode("utf-8","ignore"))
    except Exception as e:
        log_err(f"GET fail {url}: {e}"); return None

def send_telegram(text, retries=2):
    token = get_env("TELEGRAM_TOKEN")
    chat  = get_env("TELEGRAM_CHAT_ID")
    thread= get_env("TELEGRAM_THREAD_ID")
    if not token or not chat:
        log_err("TELEGRAM_TOKEN or TELEGRAM_CHAT_ID missing"); return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = {"chat_id": chat, "text": text, "disable_web_page_preview": True}
    if thread: data["message_thread_id"] = thread
    payload = urllib.parse.urlencode(data).encode("utf-8")
    backoff = 0.7
    for i in range(retries+1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=payload,
                  headers={"Content-Type":"application/x-www-form-urlencoded"}), timeout=10) as r:
                if r.status!=200: log_err(f"Telegram HTTP {r.status}")
                return
        except Exception as e:
            if i>=retries: log_err(f"Telegram send failed: {e}"); return
            time.sleep(backoff); backoff*=2

def fetch_event(eid):
    base = get_env("IMOUSE_API_BASE") or "http://127.0.0.1"
    j = http_get_json(f"{base}/api/events/view/{eid}.json")
    if not j or "event" not in j: return {}
    # ZM returns { event: { Event: {...}, Frame: {...} ... } }
    ev = j["event"].get("Event", {})
    # some installs put detection under Event.DetectionJson, some under event.DetectionJson
    detection = ev.get("DetectionJson")
    if detection is None:
        detection = j["event"].get("DetectionJson")
    return {
        "Name": ev.get("Name"),
        "Cause": ev.get("Cause"),
        "Notes": ev.get("Notes"),
        "Start": ev.get("StartDateTime"),
        "End": ev.get("EndDateTime"),
        "Length": ev.get("Length"),
        "TotScore": ev.get("TotScore"),
        "MaxScore": ev.get("MaxScore"),
        "MonitorId": str(ev.get("MonitorId") or ""),
        "DetectionJson": detection
    }

def fetch_monitor_name(mid):
    if not mid: return ""
    base = get_env("IMOUSE_API_BASE") or "http://127.0.0.1"
    j = http_get_json(f"{base}/api/monitors/view/{mid}.json")
    try: return j["monitor"]["Monitor"]["Name"]
    except Exception: return ""

_zone_token = re.compile(r'\bMotion\s*:\s*(.+)$', re.IGNORECASE)

def extract_zones(cause: str, notes: str, detection):
    zones = []

    # 1) parse cause like "Motion: ZoneA, ZoneB"
    if cause:
        m = _zone_token.search(cause)
        if m:
            zones += [z.strip() for z in m.group(1).split(",") if z.strip()]

    # 2) parse notes similarly if helpful
    if not zones and notes:
        m = _zone_token.search(notes)
        if m:
            zones += [z.strip() for z in m.group(1).split(",") if z.strip()]

    # 3) parse DetectionJson if it’s a list of detections with zone-like fields
    if isinstance(detection, list):
        for d in detection:
            for key in ("zone","Zone","name","Name","label","Label","area"):
                v = d.get(key) if isinstance(d, dict) else None
                if v and str(v).strip() not in zones:
                    zones.append(str(v).strip())

    # dedupe while keeping order
    seen = set(); out=[]
    for z in zones:
        if z not in seen:
            out.append(z); seen.add(z)
    return out

def event_link(eid):
    web = get_env("IMOUSE_WEB_BASE") or "http://127.0.0.1"
    if not web.endswith("/"): web += "/"
    return urljoin(web, f"index.php?view=event&eid={eid}")

def main():
    raw = sys.stdin.read().strip()
    eid = sys.argv[1] if len(sys.argv)>1 else ""
    mid = sys.argv[2] if len(sys.argv)>2 else ""
    body={}
    if raw:
        try: body=json.loads(raw)
        except Exception: body={}

    behavior = str(body.get("behavior","") or "alarm")
    notes_in = str(body.get("notes","") or "")

    ev = fetch_event(eid) if eid else {}
    mon_name = fetch_monitor_name(mid) if mid else ""

    cause  = ev.get("Cause") or notes_in
    notes  = ev.get("Notes") or notes_in
    length = ev.get("Length")
    maxsc  = ev.get("MaxScore")
    start  = ev.get("Start")
    detection = ev.get("DetectionJson")

    zones = extract_zones(cause, notes, detection)

    facts = []
    if length is not None: facts.append(f"{length}s")
    if maxsc is not None:  facts.append(f"Max {maxsc}")
    facts_str = " · ".join(facts) if facts else ""

    lines = ["🐭 iMouse Alert"]
    if mon_name: lines.append(f"Monitor: {mid} ({mon_name})")
    elif mid:    lines.append(f"Monitor: {mid}")
    if eid and facts_str:
        lines.append(f"Event: {eid} · {facts_str}")
    elif eid:
        lines.append(f"Event: {eid}")
    if zones:
        lines.append("Zones: " + ", ".join(zones))
    lines.append(f"Cause: {cause or behavior}")
    if start: lines.append(f"When: {start}")
    if eid:   lines.append(f"View: {event_link(eid)}")

    send_telegram("\n".join(lines))
    return 0

if __name__=="__main__": sys.exit(main())
