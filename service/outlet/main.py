"""The outlet service: python3 -m outlet.main CONFIG.json

Boot order (design 5.4): wait for a synced clock, open the ledger, top every plug up to
what the ledger says it is owed, then start selling.
"""
import os
import signal
import subprocess
import sys
import threading
import time

from . import config as cfg
from . import opview
from .checkout import Checkout
from .dongle import ReopeningDongle
from .fnn import FnnClient
from .gateway import PlugLink
from .httpd import App, serve
from .ledger import Ledger
from .ophttp import OperatorApp
from .settle import Settler

TICK_S = 1.0
FORCE_EVERY = 10        # ticks between forced reconciles: restores a plug that reset
BACKOFF_S = (1, 2, 5, 10, 30)
OPERATOR_HOST = "127.0.0.1"   # the operator screen shows channel balances: never configurable


def log(message: str) -> None:
    print(message, flush=True)      # journald adds the timestamp


def clock_synced(run=subprocess.run) -> bool:
    """M3: paid time is kept in wall-clock seconds, so an unsynced clock sells nothing."""
    try:
        done = run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                   capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and done.stdout.strip() == "yes"


def wait_until(check, what: str, sleep=time.sleep, log=log, delays=BACKOFF_S, stop=None) -> bool:
    """Call check() until it is true, backing off. False only if stopped first."""
    attempt = 0
    while True:
        try:
            if check():
                return True
            reason = ""
        except Exception as err:        # a check that raises is "not yet", and says why
            reason = f": {err!r}"
        delay = delays[min(attempt, len(delays) - 1)]
        log(f"waiting for {what}{reason} (again in {delay} s)")
        sleep(delay)
        attempt += 1
        if stop is not None and stop.is_set():
            return False


def tick(settler, checkout, n: int, sales_off_file, log=log) -> None:
    """One pass of the settle loop. Nothing here may stop the loop."""
    if sales_off_file is not None:
        checkout.enabled = not os.path.exists(sales_off_file)
    try:
        settler.settle_pass()
    except Exception as err:
        log(f"settle pass failed: {err!r}")
    try:
        settler.reconcile_all(force=n > 0 and n % FORCE_EVERY == 0)
    except Exception as err:
        log(f"reconcile failed: {err!r}")


def run_loop(settler, checkout, stop, sales_off_file, log=log, wait=None) -> None:
    wait = wait or stop.wait
    n = 0
    while not stop.is_set():
        n += 1
        tick(settler, checkout, n, sales_off_file, log)
        wait(TICK_S)


class Phase:
    """Where start-up has got to: "clock", "plugs" or "selling". Read by the operator screen."""

    def __init__(self):
        self.value = "clock"


def start_operator(conf, snapshot, log=log, serve=serve):
    """Open the operator screen's listener. Returns the server, or None when it is not
    configured or cannot be opened: selling never depends on the screen."""
    if not conf.operator_port:
        return None
    try:
        server = serve(OperatorApp(snapshot, conf.static_dir), OPERATOR_HOST, conf.operator_port,
                       log=log)
    except OSError as err:
        log(f"operator screen not started: {err}")
        return None
    log(f"operator screen on http://{OPERATOR_HOST}:{conf.operator_port}")
    return server


def run(conf, stop, radio, serve=serve, log=log) -> int:
    """Everything after the config is loaded. The operator screen comes up first, so it
    can say what start-up is waiting for; whatever was opened is closed on every way out."""
    ledger = Ledger(conf.ledger_path)
    servers = []
    try:
        fnn = FnnClient(conf.fnn_url, conf.fnn_token)
        radio_lock = threading.Lock()
        links = {name: PlugLink(radio, p["radio_id"], p["mac"], p["key"], lock=radio_lock)
                 for name, p in conf.plugs.items()}
        settler = Settler(ledger, fnn, links, log=log)
        checkout = Checkout(ledger, fnn, links, conf.products)
        phase, node = Phase(), opview.NodeCache(fnn.node_summary)

        def snapshot() -> dict:
            return opview.snapshot(ledger=ledger, health=settler.link_health(), node=node.get(),
                                   now=time.time(), board=conf.board_sockets, for_sale=set(links),
                                   phase=phase.value, sales_open=checkout.enabled)

        servers.append(start_operator(conf, snapshot, log, serve))
        if conf.require_clock_sync:
            if not wait_until(clock_synced, "the clock to sync", sleep=stop.wait, log=log, stop=stop):
                return 0
        else:
            log("WARNING: clock sync check is switched off (development only)")
        phase.value = "plugs"
        if not wait_until(lambda: settler.reconcile_all(force=True), "the plugs to answer",
                          sleep=stop.wait, log=log, stop=stop):
            return 0
        app = App(checkout, ledger, conf.products, links, conf.static_dir)
        servers.append(serve(app, conf.listen_host, conf.listen_port, log=log))
        phase.value = "selling"
        log(f"selling {sorted(links)} on http://{conf.listen_host}:{conf.listen_port}")
        run_loop(settler, checkout, stop, conf.sales_off_file, log)
    finally:
        for server in servers:
            if server is not None:
                server.shutdown_and_close()
        radio.close()
        ledger.close()
    log("stopped")
    return 0


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        conf = cfg.load(argv[1])
    except cfg.ConfigError as err:
        print(f"config: {err}", file=sys.stderr)
        return 2
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    return run(conf, stop, ReopeningDongle(lambda: conf.dongle_path))


if __name__ == "__main__":
    sys.exit(main(sys.argv))
