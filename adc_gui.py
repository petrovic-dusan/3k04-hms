"""A graphical front end for the ADC units, used instead of typing commands into `python main.py adc_01`.

    python adc_gui.py                    every unit in ADC_UNITS, one browser page with a tab per unit
    python adc_gui.py adc_01             just one unit
    python adc_gui.py adc_01 --reset     that unit starting from a fresh cabinet
    options: --port 8090   --no-browser

Start the HMS first (python -m hms), exactly as for main.py. Each unit is the same Cabinet that
main.py builds (same ADC code, same simulated hardware, same <unit>.sqlite3). Every button in the
page is turned into the CLI line you would have typed (e.g. "refill unlock 2" or "sim close 2")
and run through the same path main.py uses, so the behaviour is identical; the line is shown in
the message feed, and the page also has a box for typing any CLI command directly.

Do not run the same unit here and under main.py at the same time: both would use its UDP address.
"""
import json
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from config import ADC_UNITS, AUTHORIZED_PERSONNEL, HMS_ADDRESS, MED_THRESHOLDS, WEB_ADDRESS  # noqa: E402
from adc import messages  # noqa: E402
from adc.auth_manager import IDLE_TIMEOUT, role_of, secret_of  # noqa: E402
from adc.hardware.simulated import INJECTABLE  # noqa: E402
from adc.inventory import LOW_THRESHOLD  # noqa: E402
from main import TICK, Cabinet  # noqa: E402
from sim.control_panel import ControlPanel  # noqa: E402

PAGE = HERE / "gui" / "index.html"
DEFAULT_PORT = 8090
FEED_LIMIT = 600
TAG = re.compile(r"^\[([A-Z ]+)\] ")
BANNER = messages.text("NOTICE_COMM_LOST")


class Unit:
    # one ADC unit (a main.Cabinet) plus the message feed the page shows instead of the console.
    # only ever touched from the Engine thread, like the single loop in main.py.
    def __init__(self, unit_id, reset):
        self.unit_id = unit_id
        self.feed = []
        self.seq = 0
        self.log_view = None
        db_path = HERE / f"{unit_id}.sqlite3"
        if reset and db_path.exists():
            db_path.unlink()
        self.cabinet = Cabinet(unit_id, str(db_path))
        self.cabinet.ui.out = lambda text: self.say("screen", text)
        self.cabinet.hardware._say = lambda text: self.say("hw", text)
        self.panel = ControlPanel(self.cabinet)
        self.cabinet.boot()

    # FEED -------------------------------
    def say(self, kind, text):
        text = str(text).strip("\n")
        if not text:
            return
        tag = None
        if kind == "screen":
            if text.startswith(BANNER):
                text = text[len(BANNER):].lstrip("\n")    # the page shows the link state itself
            if text.startswith("!! ALERT"):
                kind = "alert"
            match = TAG.match(text)
            if match:
                tag, text = match.group(1), text[match.end():]
                if tag == "EVENT LOG":
                    kind = "log"
        elif kind == "hw" and text.startswith("[SIM]"):
            kind = "sim"
        self.seq += 1
        self.feed.append({"seq": self.seq, "t": time.time(), "kind": kind, "tag": tag, "text": text})
        del self.feed[:-FEED_LIMIT]

    # INPUT: the same path as the loop in main.py -------------------------------
    def run(self, line):
        words = line.split()
        if not words:
            return
        head = words[0].lower()
        if head == "login" and len(words) == 3:
            self.say("cmd", f"login {words[1]} " + "•" * 8)
        else:
            self.say("cmd", line)
        if head in ("quit", "exit"):
            self.say("info", "Close the GUI with Ctrl+C in its terminal.")
            return
        if head == "login" and len(words) == 2:
            self.say("info", "Type the secret too: login <user id> <secret> (or use the login form).")
            return
        if head == "sim":
            self.say("sim", self.panel.execute(words[1:]))
        elif not self.cabinet.powered:
            self.say("screen", "The ADC has no power.")
        else:
            command = self.cabinet.ui.parse(line)
            if command is not None:
                self.cabinet.adc.handle(*command)
                self.cabinet.tick()
                if command[0] == "repair" and command[1][:1] == ["log"]:
                    self.capture_log(command[1][1:])

    def capture_log(self, args):
        adc = self.cabinet.adc
        session = adc.auth.session
        if session is None or adc.mode.mode.value != "REPAIR" or session.role.value != "repair technician":
            return
        page = int(args[0]) if args and args[0].isdigit() and int(args[0]) > 0 else 1
        entries, offset, total = adc.log.page(page)
        self.log_view = {"page": page, "offset": offset, "total": total, "entries": entries}

    def tick(self):
        try:
            self.cabinet.tick()
        except Exception as e:                       # never let one unit stop the others
            self.say("error", f"internal error: {e!r}")

    def close(self):
        self.cabinet.close()

    # STATE FOR THE PAGE -------------------------------
    def state(self, since):
        cab = self.cabinet
        hw = cab.hardware
        names = {d: name for d, name in enumerate(MED_THRESHOLDS, 1)}
        state = {
            "unit_id": self.unit_id,
            "powered": cab.powered,
            "led": hw.led_on,
            "link_cut": cab.link.blocked,
            "skipped": cab.clock.offset,
            "mode": None, "session": None, "hms_online": None, "queued": 0,
            "faults": [], "causes": [], "lockouts": {},
            "dispense": None, "refill": None, "repair": None,
            "log_view": None,
        }
        recorded = {}
        if cab.powered:
            adc = cab.adc
            now = cab.clock.monotonic()
            session = adc.auth.session
            state.update({
                "mode": adc.mode.mode.value,
                "causes": adc.mode.causes(),
                "hms_online": adc.hms.online,
                "queued": len(adc.hms.queue),
                "faults": [{"fault_id": f.fault_id, "kind": f.kind.value, "component": f.component,
                            "raised_at": f.raised_at} for f in adc.faults.active()],
                "lockouts": {u: max(0, round(t - now)) for u, t in adc.auth.locked_until.items()
                             if t > now},
                "failures": dict(adc.auth.failures),
            })
            for drug in adc.inventory.list():
                recorded[drug.drawer] = drug
            if session is not None:
                state["session"] = {
                    "user_id": session.user_id, "role": session.role.value,
                    "idle_left": max(0, round(IDLE_TIMEOUT - (now - session.last_input))),
                }
                d, r = adc.dispensing, adc.refill
                state["dispense"] = {"phase": d.phase, "drug": d.drug, "qty": d.qty,
                                     "drawer": d.drawer, "baseline": d.baseline}
                state["refill"] = {"phase": r.phase, "drawer": r.drawer,
                                   "finishing": r.finish_by is not None}
                state["repair"] = {"finishing": adc.repair.finish_by is not None}
                if session.role.value == "repair technician":
                    state["log_view"] = self.log_view
                else:
                    self.log_view = None
            else:
                self.log_view = None
        injected = hw.injected()
        drawers = []
        for d in hw.drawers():
            drug = recorded.get(d)
            if hw.is_open(d):
                position = "open"
            elif hw.is_locked(d):
                position = "locked"
            else:
                position = "unlocked"
            drawers.append({
                "drawer": d,
                "drug": drug.name if drug else names.get(d, f"drawer {d}"),
                "recorded": drug.quantity if drug else None,
                "low": bool(drug and drug.critically_low),
                "physical": hw.true_count(d),
                "position": position,
                "injected": sorted(injected.get(d, ())),
            })
        state["drawers"] = drawers
        state["feed"] = [e for e in self.feed if e["seq"] > since]
        state["feed_seq"] = self.seq
        return state


class Engine:
    # one thread owns every Cabinet (SQLite connections must stay on the thread that opened them):
    # it runs the page's commands one at a time and ticks every unit every TICK, like main.py.
    def __init__(self, unit_ids, reset):
        self.jobs = queue.Queue()
        self.units = {}
        self.errors = {}
        self.stopping = False
        ready = threading.Event()
        self.thread = threading.Thread(target=self.loop, args=(unit_ids, reset, ready), daemon=True)
        self.thread.start()
        ready.wait()

    def loop(self, unit_ids, reset, ready):
        for unit_id in unit_ids:
            try:
                self.units[unit_id] = Unit(unit_id, reset)
            except OSError as e:
                self.errors[unit_id] = (f"Cannot use {ADC_UNITS[unit_id][0]}:{ADC_UNITS[unit_id][1]} "
                                        f"({e}). Is {unit_id} already running in another terminal?")
        ready.set()
        next_tick = time.monotonic()
        while not self.stopping:
            try:
                job, future = self.jobs.get(timeout=max(0.0, next_tick - time.monotonic()))
            except queue.Empty:
                pass
            else:
                try:
                    future.set_result(job())
                except Exception as e:
                    future.set_exception(e)
            if time.monotonic() >= next_tick:
                for unit in self.units.values():
                    unit.tick()
                next_tick = time.monotonic() + TICK
        for unit in self.units.values():
            unit.close()

    def call(self, job):
        future = Future()
        self.jobs.put((job, future))
        return future.result(timeout=60)

    def stop(self):
        self.stopping = True
        self.thread.join(timeout=5)


def make_handler(engine):
    info = {
        "units": list(engine.units),
        "errors": engine.errors,
        "users": [{"user_id": u, "role": role_of(u).value if role_of(u) else None,
                   "demo_secret": secret_of(u)} for u in AUTHORIZED_PERSONNEL],
        "drugs": list(MED_THRESHOLDS),
        "injectable": list(INJECTABLE),
        "low_threshold": LOW_THRESHOLD,
        "idle_timeout": IDLE_TIMEOUT,
        "hms": f"{HMS_ADDRESS[0]}:{HMS_ADDRESS[1]}",
        "dashboard": f"http://{WEB_ADDRESS[0]}:{WEB_ADDRESS[1]}/",
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/info":
                self.json(200, info)
            elif url.path == "/api/state":
                query = parse_qs(url.query)
                unit = self.unit(query.get("unit", [""])[0])
                if unit is None:
                    return
                since = int(query.get("since", ["0"])[0] or 0)
                self.json(200, engine.call(lambda: unit.state(since)))
            else:
                self.send(404, b"Not found.", "text/plain")

        def do_POST(self):
            if urlparse(self.path).path != "/api/run":
                self.send(404, b"Not found.", "text/plain")
                return
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            except ValueError:
                self.json(400, {"error": "bad JSON"})
                return
            unit = self.unit(body.get("unit", ""))
            if unit is None:
                return
            lines = body.get("lines") or [body.get("line", "")]
            since = int(body.get("since", 0))

            def job():
                for line in lines:
                    unit.run(str(line))
                return unit.state(since)
            self.json(200, engine.call(job))

        def unit(self, unit_id):
            unit = engine.units.get(unit_id)
            if unit is None:
                self.json(404, {"error": f"unknown unit {unit_id!r}"})
            return unit

        def json(self, code, body):
            self.send(code, json.dumps(body, default=str).encode(), "application/json")

        def send(self, code, body, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    args = sys.argv[1:]
    port = DEFAULT_PORT
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1])
        del args[i:i + 2]
    units = [a for a in args if not a.startswith("--")]
    bad = [u for u in units if u not in ADC_UNITS]
    if bad:
        print(f"unknown unit(s): {', '.join(bad)}. Units in config.py: {', '.join(ADC_UNITS)}")
        print("usage: python adc_gui.py [<unit> ...] [--reset] [--port N] [--no-browser]")
        return 2
    units = units or list(ADC_UNITS)

    engine = Engine(units, "--reset" in args)
    for message in engine.errors.values():
        print(message)
    if not engine.units:
        engine.stop()
        return 1
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(engine))
    except OSError as e:
        print(f"Cannot open the GUI on port {port} ({e}). Try --port with another number.")
        engine.stop()
        return 1
    server.daemon_threads = True
    url = f"http://127.0.0.1:{port}/"
    print(f"ADC GUI for {', '.join(engine.units)} at {url}   (HMS expected at "
          f"{HMS_ADDRESS[0]}:{HMS_ADDRESS[1]}; Ctrl+C to stop)")
    if "--no-browser" not in args:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.stop()
        print("\nADC GUI stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
