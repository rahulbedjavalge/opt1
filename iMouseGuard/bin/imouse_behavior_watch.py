#!/usr/bin/env python3
import os, json, time, re, datetime
from typing import Dict

# reuse helpers from the hook
from imouse_hook_alert import get_env, http_get_json, log_err
try:
    from imouse_hook_alert import send_telegram_with_thread
except Exception:
    from imouse_hook_alert import send_telegram as _send
    def send_telegram_with_thread(text: str, thread_id: str = ""):
        if thread_id:
            os.environ['TELEGRAM_THREAD_ID'] = str(thread_id)
        _send(text)

STATE_FILE = "/opt1/iMouseGuard/var/absence_state.json"
os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)

CAUSE_RE = re.compile(r"^\s*Motion\s*:\s*(.+)$", re.IGNORECASE)

def load_state() -> Dict[str, float]:
    try:
        with open(STATE_FILE, "r") as f: return json.load(f)
    except Exception:
        return {}

def save_state(s: Dict[str, float]) -> None:
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f: json.dump(s, f)
    os.replace(tmp, STATE_FILE)

def parse_ts(s: str) -> float:
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()
    except Exception:
        return 0.0

def minutes_since(ts: float) -> float:
    if not ts: return 1e9
    return (time.time() - ts) / 60.0

def latest_zone_hits(api_base: str, monitor_id: str) -> Dict[str, float]:
    url = f"{api_base}/api/events/index/MonitorId:{monitor_id}.json?sort=StartDateTime&direction=desc&limit=150"
    j = http_get_json(url) or {}
    hits: Dict[str, float] = {}
    for row in j.get("events", []):
        ev = row.get("Event", {})
        cause = str(ev.get("Cause") or "")
        m = CAUSE_RE.match(cause)
        if not m: continue
        zones_str = m.group(1)
        zones = [z.strip() for z in zones_str.split(",") if z.strip()]
        ts = parse_ts(ev.get("StartDateTime") or "")
        for z in zones:
            if ts and ts > hits.get(z, 0):
                hits[z] = ts
    return hits

def count_zone_hits_in_window(api_base: str, monitor_id: str, zone_name: str, window_min: int) -> int:
    url = f"{api_base}/api/events/index/MonitorId:{monitor_id}.json?sort=StartDateTime&direction=desc&limit=300"
    j = http_get_json(url) or {}
    cutoff = time.time() - (window_min * 60)
    n = 0
    for row in j.get("events", []):
        ev = row.get("Event", {})
        ts = parse_ts(ev.get("StartDateTime") or "")
        if ts < cutoff: break
        cause = str(ev.get("Cause") or "")
        m = CAUSE_RE.match(cause)
        if not m: continue
        zones = [z.strip().lower() for z in m.group(1).split(",") if z.strip()]
        if zone_name.strip().lower() in zones:
            n += 1
    return n

def run_once():
    api = get_env("IMOUSE_API_BASE") or "http://127.0.0.1"
    mon = get_env("ABSENCE_MONITOR_ID") or "21"

    zone_litter   = get_env("ABSENCE_LITTER_ZONE") or "Litter"
    zone_drinker  = get_env("ABSENCE_DRINKER_ZONE") or "Drinker"
    lim_litter    = int(get_env("ABSENCE_LITTER_MAX_MIN") or "12")
    lim_drinker   = int(get_env("ABSENCE_DRINKER_MAX_MIN") or "30")
    cd_absence    = int(get_env("ABSENCE_COOLDOWN_MIN") or "30")

    overuse_limit = int(get_env("DRINK_OVERUSE_LIMIT") or "20")
    overuse_win   = int(get_env("DRINK_OVERUSE_WINDOW_MIN") or "60")
    overuse_cd    = int(get_env("DRINK_OVERUSE_COOLDOWN_MIN") or "60")

    hits = latest_zone_hits(api, mon)
    state = load_state()

    # Litter absence
    last_lit = hits.get(zone_litter, 0.0)
    ago_lit  = minutes_since(last_lit)
    last_sent_lit = float(state.get(f"sent_abs_{zone_litter}", 0))
    if ago_lit >= lim_litter and minutes_since(last_sent_lit) >= cd_absence:
        thread = get_env("TELEGRAM_THREAD_ID_LITTER") or ""
        msg = f"⚠️ LITTER ABSENCE — no motion in {zone_litter} for {int(ago_lit)} min (monitor {mon})"
        send_telegram_with_thread(msg, thread)
        state[f"sent_abs_{zone_litter}"] = time.time()

    # Drinker absence
    last_drk = hits.get(zone_drinker, 0.0)
    ago_drk  = minutes_since(last_drk)
    last_sent_drk = float(state.get(f"sent_abs_{zone_drinker}", 0))
    if ago_drk >= lim_drinker and minutes_since(last_sent_drk) >= cd_absence:
        thread = get_env("TELEGRAM_THREAD_ID_DRINK") or ""
        msg = f"⚠️ DRINK INACTIVE — no motion in {zone_drinker} for {int(ago_drk)} min (monitor {mon})"
        send_telegram_with_thread(msg, thread)
        state[f"sent_abs_{zone_drinker}"] = time.time()

    # Drinker overuse
    cnt = count_zone_hits_in_window(api, mon, zone_drinker, overuse_win)
    last_sent_over = float(state.get("sent_overuse_drink", 0))
    if cnt >= overuse_limit and minutes_since(last_sent_over) >= overuse_cd:
        thread = get_env("TELEGRAM_THREAD_ID_DRINK") or ""
        msg = f"⚠️ DRINK OVERUSE — {cnt} events in last {overuse_win} min (monitor {mon})"
        send_telegram_with_thread(msg, thread)
        state["sent_overuse_drink"] = time.time()

    save_state(state)

if __name__ == "__main__":
    if os.getenv("RUN_ONCE") == "1":
        run_once()
    else:
        while True:
            run_once()
            time.sleep(60)
