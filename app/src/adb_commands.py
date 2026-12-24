from src import constants, custom_utils, screen_utils, log_utils
from src.execution_variables import current_run
import re
import struct
import adbutils
import cv2
import numpy as np
from PIL import Image
import time

log = log_utils.get_logger()
_active_display_id = None
_active_real_display_id = None
_input_display_id = None
_use_raw_screencap = None

def update_adb_connection(reconfigure_screen):
    global _active_display_id, _active_real_display_id, _input_display_id, _use_raw_screencap
    log.info("Starting update_adb_connection")
    current_run.adb_device = None
    _active_display_id = None
    _active_real_display_id = None
    _input_display_id = None
    _use_raw_screencap = None
    # Initialize the ADB client
    adb = adbutils.AdbClient(host="127.0.0.1", port=5037)

    # Kill the ADB server (optional, but sometimes helps)
    try:
        adb.server_kill()
    except Exception as ex:
        log.warning(f"Failed to kill ADB server: {ex}")

    # List connected devices (retry if the server is still restarting/closing)
    try:
        adb.device_list()
    except Exception as ex:
        log.warning(f"Initial ADB device_list failed: {ex}")

    time.sleep(5)
    devices = []
    for attempt in range(3):
        try:
            devices = adb.device_list()
            break
        except Exception as ex:
            log.warning(f"ADB device_list failed (attempt {attempt + 1}/3): {ex}")
            time.sleep(1)

    try:
        devices.append(adb.device())
    except Exception as ex:
        pass

    # Try to connect to each device and run a test command
    for device in devices:
        try:
            # Connect to the device
            adb.connect(device.serial)

            # Test command: run a simple command (e.g., checking the screen size)
            output = device.shell("wm size")
            log.info(f"Connected and ran command on device {device.serial}: {str(output)}")
            current_run.adb_device = device
            break
        except Exception as e:
            print(f"Failed to connect or run command on device {device.serial}: {e}")
    if not current_run.adb_device:
        log.info("No devices were successfully connected.")
        return
    elif reconfigure_screen:
        configure_screen()
    return


def _get_input_display_id():
    global _input_display_id
    if _input_display_id is not None:
        return _input_display_id
    try:
        output = current_run.adb_device.shell("dumpsys display") #type: ignore
        target_res = screen_utils.get_screen().resolution
        blocks = re.split(r"(?=Display\s+\d+:|\bmDisplayId=\d+)", output)
        displays = []
        for blk in blocks:
            id_m = re.search(r"mDisplayId=(\d+)", blk)
            if not id_m:
                continue
            did = int(id_m.group(1))
            state_m = re.search(r"\bmState=(ON|OFF|DOZE)\b", blk)
            state = state_m.group(1) if state_m else ""
            res_m = re.search(r"(\d{3,4})\s*x\s*(\d{3,4})", blk)
            res = f"{res_m.group(1)}x{res_m.group(2)}" if res_m else ""
            if res or state:
                displays.append((did, state, res))
        if displays:
            log.info(f"ADB displays (id, state, res): {displays} (target_res={target_res})")
            for did, state, res in displays:
                if state == "ON" and target_res and res == target_res:
                    _input_display_id = did
                    return _input_display_id
            for did, state, res in displays:
                if target_res and res == target_res:
                    _input_display_id = did
                    return _input_display_id
            for did, state, _ in displays:
                if state == "ON":
                    _input_display_id = did
                    return _input_display_id
    except Exception as ex:
        log.debug(f"Failed to query dumpsys display: {ex}")
    return _active_display_id


def adb_run_swipe(from_x, from_y, to_x, to_y, delay, source, skip_on_error=False, skip_extra_debug=False):
    try:
        if source == "loop" and not current_run.is_loop_active:
            log.info("Skipping Swipe Because Loop Was Deactivated")
            return False
        input_did = _get_input_display_id()
        display_arg = f"-d {input_did} " if input_did is not None else ""
        cmd = f"input {display_arg}swipe {from_x} {from_y} {to_x} {to_y} {delay}"
        log.debug(f"Swiping at: {from_x} {from_y} {to_x} {to_y} {delay} (cmd='{cmd}')")
        output = current_run.adb_device.shell(cmd) #type: ignore
        if output and str(output).strip():
            log.warning(f"adb_run_swipe shell output: {str(output).strip()}")
            return False
        if not skip_extra_debug and custom_utils.is_extra_debug_active():
            custom_utils.save_extra_debug_image([[from_x, from_y], [to_x, to_y]], "swipe")
        return True
    except Exception as ex:
        log.warning(f"adb_run_swipe failed (skip_on_error={skip_on_error}): {ex}")
        if skip_on_error:
            return False
        update_adb_connection(reconfigure_screen=True)
        return adb_run_swipe(from_x, from_y, to_x, to_y, delay, source, skip_on_error=True, skip_extra_debug=skip_extra_debug)


def adb_run_tap(x ,y, source, skip_on_error=False, skip_extra_debug=False):
    try:
        if source == "loop" and not current_run.is_loop_active:
            log.info("Skipping Tap Because Loop Was Deactivated")
            return
        input_did = _get_input_display_id()
        display_arg = f"-d {input_did} " if input_did is not None else ""
        cmd = f"input {display_arg}tap {x} {y}"
        log.debug(f"Tapping at: {x}, {y} (cmd='{cmd}')")
        output = current_run.adb_device.shell(cmd) #type: ignore
        if output and str(output).strip():
            log.warning(f"adb_run_tap shell output: {str(output).strip()}")
        if not skip_extra_debug and custom_utils.is_extra_debug_active():
            custom_utils.save_extra_debug_image([[x, y]], "tap")
    except:
        if skip_on_error:
            return
        update_adb_connection(reconfigure_screen=True)
        adb_run_tap(x ,y, source, skip_on_error=True, skip_extra_debug=skip_extra_debug)


def _is_black_image(pil_img):
    if pil_img is None:
        return True
    extrema = pil_img.getextrema()
    if isinstance(extrema[0], tuple):
        return all(lo == 0 and hi == 0 for lo, hi in extrema)
    return extrema == (0, 0)


def _get_real_display_ids():
    try:
        output = current_run.adb_device.shell("dumpsys SurfaceFlinger --display-id") #type: ignore
        return re.findall(r"Display\s+(\d+)\b", output)
    except Exception as ex:
        log.debug(f"Failed to query real display IDs: {ex}")
        return []


def _get_display_indices():
    return list(range(len(_get_real_display_ids())))


def _capture_raw_screencap_bgr(real_display_id=None):
    """Capture a display via raw `screencap` (RGBA_8888) and return BGR ndarray."""
    cmd = ["screencap"]
    if real_display_id is not None:
        cmd.extend(["-d", str(real_display_id)])
    raw = current_run.adb_device.shell(cmd, encoding=None) #type: ignore
    if not raw or len(raw) < 16:
        return None
    w, h, fmt = struct.unpack_from("<III", raw, 0)
    if fmt != 1 or w <= 0 or h <= 0:
        return None
    pixel_bytes = w * h * 4
    header_len = len(raw) - pixel_bytes
    if header_len not in (12, 16):
        return None
    rgba = np.frombuffer(raw, dtype=np.uint8, offset=header_len).reshape((h, w, 4))
    bgr = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
    if not bgr.any():
        return None
    return bgr


def _capture_png_screencap_bgr(real_display_id=None):
    """Capture a display via `screencap -p` and decode directly into a BGR ndarray."""
    cmd = ["screencap", "-p"]
    if real_display_id is not None:
        cmd.extend(["-d", str(real_display_id)])
    png_bytes = current_run.adb_device.shell(cmd, encoding=None) #type: ignore
    if not png_bytes:
        return None
    bgr = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    if bgr is None or not bgr.any():
        return None
    return bgr


def _discover_and_probe_capture_cv2():
    """Find the active non-black display, benchmark raw vs PNG once, and return the frame."""
    global _active_display_id, _active_real_display_id, _input_display_id, _use_raw_screencap

    found_rid = None
    found_idx = None
    raw_img = None
    raw_dt = float("inf")
    png_img = None
    png_dt = float("inf")

    try:
        t0 = time.perf_counter()
        raw_img = _capture_raw_screencap_bgr(None)
        if raw_img is not None:
            raw_dt = time.perf_counter() - t0
    except Exception as ex:
        log.debug(f"Raw screencap on default display failed: {ex}")
        raw_img = None

    if raw_img is None:
        real_ids = _get_real_display_ids()
        for idx, rid in enumerate(real_ids):
            try:
                t0 = time.perf_counter()
                cand_raw = _capture_raw_screencap_bgr(rid)
                if cand_raw is not None:
                    raw_img = cand_raw
                    raw_dt = time.perf_counter() - t0
                    found_rid = rid
                    found_idx = idx
                    break
            except Exception as ex:
                log.debug(f"Raw screencap on display {rid} failed: {ex}")
            try:
                t0 = time.perf_counter()
                cand_png = _capture_png_screencap_bgr(rid)
                if cand_png is not None:
                    png_img = cand_png
                    png_dt = time.perf_counter() - t0
                    found_rid = rid
                    found_idx = idx
                    break
            except Exception as ex:
                log.debug(f"PNG screencap on display {rid} failed: {ex}")

    if raw_img is None and png_img is None:
        return None

    # Benchmark the opposite format once on the discovered active display.
    if png_img is None:
        try:
            t0 = time.perf_counter()
            cand_png = _capture_png_screencap_bgr(found_rid)
            if cand_png is not None:
                png_img = cand_png
                png_dt = time.perf_counter() - t0
        except Exception as ex:
            log.debug(f"PNG screencap probe failed (display={found_rid}): {ex}")
    elif raw_img is None:
        try:
            t0 = time.perf_counter()
            cand_raw = _capture_raw_screencap_bgr(found_rid)
            if cand_raw is not None:
                raw_img = cand_raw
                raw_dt = time.perf_counter() - t0
        except Exception as ex:
            log.debug(f"Raw screencap probe failed (display={found_rid}): {ex}")

    if found_idx != _active_display_id:
        _input_display_id = None
    _active_real_display_id = found_rid
    _active_display_id = found_idx

    if raw_img is not None and raw_dt < png_dt:
        _use_raw_screencap = True
        log.info(
            f"ADB capture mode: raw (display={found_rid}, raw={raw_dt*1000:.0f}ms, png={png_dt*1000:.0f}ms)"
        )
        return raw_img
    if png_img is not None:
        _use_raw_screencap = False
        log.info(
            f"ADB capture mode: PNG (display={found_rid}, raw={raw_dt*1000:.0f}ms, png={png_dt*1000:.0f}ms)"
        )
        return png_img
    _use_raw_screencap = True
    log.info(f"ADB capture mode: raw (display={found_rid}, raw={raw_dt*1000:.0f}ms, png=unavailable)")
    return raw_img


def adb_run_screenshot_cv2(skip_on_error=False):
    """Capture screen and return a BGR OpenCV ndarray using cached display and faster format."""
    global _active_real_display_id, _use_raw_screencap
    try:
        if _use_raw_screencap is None:
            probed = _discover_and_probe_capture_cv2()
            if probed is not None:
                return probed
        elif _use_raw_screencap:
            try:
                bgr = _capture_raw_screencap_bgr(_active_real_display_id)
                if bgr is not None:
                    return bgr
                log.warning("Raw screencap returned invalid/black frame; re-probing display")
            except Exception as ex:
                log.warning(f"Raw screencap failed; re-probing display: {ex}")
            _use_raw_screencap = None
            _active_real_display_id = None
            probed = _discover_and_probe_capture_cv2()
            if probed is not None:
                return probed
        else:
            try:
                bgr = _capture_png_screencap_bgr(_active_real_display_id)
                if bgr is not None:
                    return bgr
                log.warning("PNG screencap returned invalid/black frame; re-probing display")
            except Exception as ex:
                log.warning(f"PNG screencap failed; re-probing display: {ex}")
            _use_raw_screencap = None
            _active_real_display_id = None
            probed = _discover_and_probe_capture_cv2()
            if probed is not None:
                return probed

        img = adb_run_screenshot(skip_on_error=True)
        if img is None:
            return None
        return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    except Exception as ex:
        log.warning(f"adb_run_screenshot_cv2 failed: {ex}")
        if skip_on_error:
            return None
        update_adb_connection(reconfigure_screen=True)
        return adb_run_screenshot_cv2(skip_on_error=True)


def adb_run_screenshot(skip_on_error=False):
    global _active_display_id, _input_display_id, _use_raw_screencap
    try:
        img = current_run.adb_device.screenshot(display_id=_active_display_id) #type: ignore
        if _is_black_image(img):
            for did in _get_display_indices():
                if did == _active_display_id:
                    continue
                candidate = current_run.adb_device.screenshot(display_id=did) #type: ignore
                if not _is_black_image(candidate):
                    _active_display_id = did
                    _input_display_id = None
                    _use_raw_screencap = False
                    log.info(f"Switched ADB screenshot display_id index to {did}")
                    return candidate
        return img
    except Exception as ex:
        log.warning(f"adb_run_screenshot failed: {ex}")
        if skip_on_error:
            return
        update_adb_connection(reconfigure_screen=True)
        return adb_run_screenshot(skip_on_error=True)


def adb_run_screen_size(skip_on_error=False):
    try:
        return current_run.adb_device.shell("wm size") #type: ignore
    except:
        if skip_on_error:
            log.debug("Couldn't find ADB active connection")
            return None
        update_adb_connection(reconfigure_screen=True)
        return adb_run_screen_size(skip_on_error=True)


def configure_screen_for_resolution(resolution):
    global _input_display_id
    _input_display_id = None
    resolution = re.sub(r"\s+", "", resolution)
    if resolution in constants.RESOLUTIONS:
        screen_utils.update_screen(constants.RESOLUTIONS[resolution], resolution=resolution)
        log.info(f"Configured screen resolution: {resolution}")
        return True
    log.error(f"Couldn't load screen resolution: '{resolution}' is not in constants.RESOLUTIONS")
    return False


def configure_screen():
    try:
        response = current_run.adb_device.shell("wm size") #type: ignore
        resolution = re.findall(r"\b\d{2,4}\s*x\s*\d{2,4}\b", response)[0] #type: ignore
        configure_screen_for_resolution(resolution)
    except Exception as ex:
        log.error(f"Couldn't load screen resolution: {ex}")
        pass

update_adb_connection(reconfigure_screen=True)