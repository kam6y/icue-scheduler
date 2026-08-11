"""Keep iCUE lighting dark during a nightly window, then hand it back.

Takes exclusive lighting control through the iCUE SDK and paints every LED
black for the duration of the window. When the process exits, iCUE reclaims
control and resumes whatever lighting was configured before.

Nothing is ever written to iCUE's own settings, profiles or murals.
"""

import argparse
import ctypes
import datetime as dt
import logging
import os
import signal
import sys
import threading

from cuesdk import (CueSdk, CorsairAccessLevel, CorsairDeviceFilter,
                    CorsairDeviceType, CorsairError, CorsairLedColor,
                    CorsairSessionState)

CONNECT_TIMEOUT_SEC = 60
REAPPLY_INTERVAL_SEC = 5.0
LAYER_PRIORITY = 250

# Named mutex so the daily task and the logon task cannot both run an instance.
# Per logon session is enough, hence the Local\ prefix.
MUTEX_NAME = "Local\\iCUE-Night-Light"
ERROR_ALREADY_EXISTS = 183

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "night.log")

log = logging.getLogger("icue-night")
stop = threading.Event()
_mutex = None


def setup_logging(mode="w"):
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = logging.FileHandler(LOG_PATH, mode=mode, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    # sys.stderr is None when launched through pythonw.exe
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        log.addHandler(sh)


def acquire_single_instance_lock():
    """Return True if no other instance holds the lock.

    The handle is deliberately kept alive for the lifetime of the process.
    """
    global _mutex
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return False
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return False
    _mutex = handle
    return True


def parse_hhmm(value):
    try:
        hh, mm = value.split(":")
        return dt.time(int(hh), int(mm))
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError(f"expected HH:MM, got {value!r}")


def in_window(now, start, end):
    """Whether now falls inside the dark window, wrapping past midnight."""
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end


def next_occurrence(now, target):
    """The first datetime at or after now whose time of day is target."""
    today = now.replace(hour=target.hour, minute=target.minute,
                        second=0, microsecond=0)
    return today if today > now else today + dt.timedelta(days=1)


LOST_STATES = (CorsairSessionState.CSS_ConnectionLost,
               CorsairSessionState.CSS_Closed,
               CorsairSessionState.CSS_Timeout,
               CorsairSessionState.CSS_ConnectionRefused)


class Session:
    """Holds the SDK session and tracks whether it is currently connected.

    Restarting iCUE drops the session, but the SDK retries once a second on
    its own and the same session comes back once iCUE is up again. A process
    cannot open a second session (a second connect() returns
    CE_InvalidOperation), so all this class does is watch the state.

    While disconnected the SDK emits Connecting/Timeout every second, so only
    actual transitions are logged.
    """

    def __init__(self):
        self.sdk = CueSdk()
        self.connected = threading.Event()
        self._settled = threading.Event()
        self._final_state = None

    def _on_state_changed(self, evt):
        state = evt.state
        if state == CorsairSessionState.CSS_Connected:
            if not self.connected.is_set():
                log.info("connected to iCUE")
            self.connected.set()
        elif state in LOST_STATES:
            if self.connected.is_set():
                log.warning("lost connection to iCUE (%s) - waiting for the "
                            "SDK to reconnect", state)
            self.connected.clear()

        if state == CorsairSessionState.CSS_Connected or state in LOST_STATES:
            self._final_state = state
            self._settled.set()

    def open(self):
        """Open the initial connection. True on success."""
        err = self.sdk.connect(self._on_state_changed)
        if err != CorsairError.CE_Success:
            log.error("connect() failed: %s", err)
            return False

        if not self._settled.wait(CONNECT_TIMEOUT_SEC):
            log.error("no connection to iCUE within %d seconds",
                      CONNECT_TIMEOUT_SEC)
            return False

        if self._final_state != CorsairSessionState.CSS_Connected:
            log.error("could not connect to iCUE: %s", self._final_state)
            return False

        return True


def blackout(sdk, controlled):
    """Take control of every connected device and paint all its LEDs black."""
    devices, err = sdk.get_devices(
        CorsairDeviceFilter(device_type_mask=CorsairDeviceType.CDT_All))
    if err != CorsairError.CE_Success or not devices:
        log.warning("get_devices: %s", err)
        return

    seen = set()
    for device in devices:
        did = device.device_id
        seen.add(did)

        if did not in controlled:
            err = sdk.request_control(
                did, CorsairAccessLevel.CAL_ExclusiveLightingControl)
            if err != CorsairError.CE_Success:
                log.warning("no exclusive control of %s: %s - continuing in "
                            "shared mode", did, err)
            info, _ = sdk.get_device_info(did)
            log.info("controlling: %s", getattr(info, "model", did))
            controlled.add(did)

        positions, err = sdk.get_led_positions(did)
        if err != CorsairError.CE_Success or not positions:
            log.warning("get_led_positions (%s): %s", did, err)
            continue

        colors = [CorsairLedColor(id=p.id, r=0, g=0, b=0, a=255)
                  for p in positions]
        err = sdk.set_led_colors(did, colors)
        if err != CorsairError.CE_Success:
            log.warning("set_led_colors (%s): %s", did, err)

    # Forget devices that went away so control is re-requested if they return
    controlled.intersection_update(seen)


def on_signal(signum, _frame):
    log.info("got signal %s - shutting down", signum)
    stop.set()


def main():
    parser = argparse.ArgumentParser(
        description="Keep iCUE lighting off during a nightly window")
    parser.add_argument("--start", type=parse_hhmm, default=dt.time(23, 0),
                        help="when lights go off, HH:MM (default 23:00)")
    parser.add_argument("--end", type=parse_hhmm, default=dt.time(7, 0),
                        help="when lights come back, HH:MM (default 07:00)")
    parser.add_argument("--force", action="store_true",
                        help="go dark even outside the window (for testing)")
    parser.add_argument("--duration", type=int, default=0,
                        help="go dark for N seconds, then exit (for testing)")
    args = parser.parse_args()

    # Check before opening the log: opening it would truncate the log of the
    # instance that is already running.
    if not acquire_single_instance_lock():
        setup_logging(mode="a")
        log.info("another instance is already running - nothing to do")
        return 0

    setup_logging()

    now = dt.datetime.now()
    if args.duration > 0:
        deadline = now + dt.timedelta(seconds=args.duration)
    else:
        if not args.force and not in_window(now.time(), args.start, args.end):
            log.info("%s is outside the dark window (%s-%s) - nothing to do",
                     now.strftime("%H:%M"), args.start.strftime("%H:%M"),
                     args.end.strftime("%H:%M"))
            return 0
        deadline = next_occurrence(now, args.end)

    log.info("going dark, lights return at %s",
             deadline.strftime("%Y-%m-%d %H:%M:%S"))

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    session = Session()
    if not session.open():
        return 1

    controlled = set()
    try:
        session.sdk.set_layer_priority(LAYER_PRIORITY)
        while not stop.is_set():
            remaining = (deadline - dt.datetime.now()).total_seconds()
            if remaining <= 0:
                log.info("end of the window reached")
                break

            if not session.connected.is_set():
                # iCUE is down. Wait for the SDK to reconnect and drop the
                # tracking set so control is re-requested once it is back.
                controlled.clear()
                stop.wait(min(REAPPLY_INTERVAL_SEC, remaining))
                continue

            if not controlled:
                session.sdk.set_layer_priority(LAYER_PRIORITY)

            blackout(session.sdk, controlled)
            stop.wait(min(REAPPLY_INTERVAL_SEC, remaining))
    finally:
        log.info("releasing control back to iCUE")
        for did in controlled:
            err = session.sdk.release_control(did)
            if err != CorsairError.CE_Success:
                log.warning("release_control (%s): %s", did, err)
        # Give iCUE a moment to act on the release
        threading.Event().wait(1.0)
        log.info("done")
        logging.shutdown()
        # sdk.disconnect() crashes inside the iCUESDK DLL (0xC000001D), so it
        # is never called. Exiting closes the session and iCUE takes over.
        os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
