"""就寝時間帯に iCUE のライティングを消灯し、起床時刻に元のキャンバスへ戻す常駐スクリプト。

iCUE SDK の排他ライティング制御を取得して全 LED を黒で塗り続ける。
プロセスが終了すると iCUE が制御を取り戻し、キャンバス設定がそのまま復帰する。
iCUE 側の設定・プロファイル・キャンバスには一切書き込まない。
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

# ログオン時タスクと毎日タスクが重なっても二重に走らせないための名前付きミューテックス。
# ログオンセッション単位でよいので Local\ を使う。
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
    # pythonw.exe 経由だと sys.stderr が None になるためガードする
    if sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        log.addHandler(sh)


def acquire_single_instance_lock():
    """多重起動でなければ True。ハンドルはプロセス終了まで保持する。"""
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
        raise argparse.ArgumentTypeError(f"HH:MM 形式で指定してください: {value!r}")


def in_window(now, start, end):
    """now が消灯時間帯の中かどうか。日付をまたぐ指定 (23:00-07:00) に対応する。"""
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end


def next_occurrence(now, target):
    """now 以降で最初に target 時刻になる datetime を返す。"""
    today = now.replace(hour=target.hour, minute=target.minute,
                        second=0, microsecond=0)
    return today if today > now else today + dt.timedelta(days=1)


LOST_STATES = (CorsairSessionState.CSS_ConnectionLost,
               CorsairSessionState.CSS_Closed,
               CorsairSessionState.CSS_Timeout,
               CorsairSessionState.CSS_ConnectionRefused)


class Session:
    """iCUE との接続を保持し、接続状態を追跡する。

    iCUE が再起動されるとセッションは切れるが、SDK が 1 秒ごとに自動で
    再接続を試み、iCUE が戻れば同じセッションが復活する。プロセス内で
    セッションを張り直すことはできない (2 回目の connect() は
    CE_InvalidOperation) ので、ここでは状態を見張るだけにする。
    切断中は Connecting/Timeout が毎秒飛んでくるのでログには残さない。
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
                log.info("iCUE に接続しました")
            self.connected.set()
        elif state in LOST_STATES:
            if self.connected.is_set():
                log.warning("iCUE との接続が切れました (%s) — 自動再接続を待ちます",
                            state)
            self.connected.clear()

        if state == CorsairSessionState.CSS_Connected or state in LOST_STATES:
            self._final_state = state
            self._settled.set()

    def open(self):
        """初回接続。成功したら True。"""
        err = self.sdk.connect(self._on_state_changed)
        if err != CorsairError.CE_Success:
            log.error("connect() に失敗: %s", err)
            return False

        if not self._settled.wait(CONNECT_TIMEOUT_SEC):
            log.error("%d 秒以内に iCUE へ接続できませんでした", CONNECT_TIMEOUT_SEC)
            return False

        if self._final_state != CorsairSessionState.CSS_Connected:
            log.error("iCUE へ接続できませんでした: %s", self._final_state)
            return False

        return True


def blackout(sdk, controlled):
    """接続中の全デバイスの排他制御を取り、全 LED を黒で塗る。"""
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
                log.warning("排他制御を取得できませんでした (%s): %s — 共有モードで続行",
                            did, err)
            info, _ = sdk.get_device_info(did)
            log.info("制御開始: %s", getattr(info, "model", did))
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

    # 取り外されたデバイスは追跡対象から外し、再接続時に制御を取り直す
    controlled.intersection_update(seen)


def on_signal(signum, _frame):
    log.info("シグナル %s を受信 — 終了します", signum)
    stop.set()


def main():
    parser = argparse.ArgumentParser(
        description="指定時間帯だけ iCUE のライティングを消灯する")
    parser.add_argument("--start", type=parse_hhmm, default=dt.time(23, 0),
                        help="消灯開始時刻 HH:MM (既定 23:00)")
    parser.add_argument("--end", type=parse_hhmm, default=dt.time(7, 0),
                        help="点灯復帰時刻 HH:MM (既定 07:00)")
    parser.add_argument("--force", action="store_true",
                        help="現在時刻が時間帯外でも消灯する (動作確認用)")
    parser.add_argument("--duration", type=int, default=0,
                        help="指定秒数だけ消灯して終了する (動作確認用)")
    args = parser.parse_args()

    # ログを開く前に判定する。開くと既存インスタンスのログを切り詰めてしまう。
    if not acquire_single_instance_lock():
        setup_logging(mode="a")
        log.info("既に別のインスタンスが動いているので何もしません")
        return 0

    setup_logging()

    now = dt.datetime.now()
    if args.duration > 0:
        deadline = now + dt.timedelta(seconds=args.duration)
    else:
        if not args.force and not in_window(now.time(), args.start, args.end):
            log.info("現在 %s は消灯時間帯 (%s-%s) の外なので何もしません",
                     now.strftime("%H:%M"), args.start.strftime("%H:%M"),
                     args.end.strftime("%H:%M"))
            return 0
        deadline = next_occurrence(now, args.end)

    log.info("消灯します。復帰予定: %s", deadline.strftime("%Y-%m-%d %H:%M:%S"))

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
                log.info("復帰時刻になりました")
                break

            if not session.connected.is_set():
                # iCUE が落ちている間。SDK の自動再接続を待ち、復帰したら
                # 制御を取り直せるよう追跡状態を捨てておく。
                controlled.clear()
                stop.wait(min(REAPPLY_INTERVAL_SEC, remaining))
                continue

            if not controlled:
                session.sdk.set_layer_priority(LAYER_PRIORITY)

            blackout(session.sdk, controlled)
            stop.wait(min(REAPPLY_INTERVAL_SEC, remaining))
    finally:
        log.info("制御を解放して iCUE に戻します")
        for did in controlled:
            err = session.sdk.release_control(did)
            if err != CorsairError.CE_Success:
                log.warning("release_control (%s): %s", did, err)
        # 解放要求が iCUE 側に届くまで少し待つ
        threading.Event().wait(1.0)
        log.info("完了")
        logging.shutdown()
        # sdk.disconnect() は iCUESDK の DLL 内でクラッシュする (0xC000001D) ため
        # 呼ばない。プロセス終了でセッションは閉じられ、iCUE が制御を取り戻す。
        os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
