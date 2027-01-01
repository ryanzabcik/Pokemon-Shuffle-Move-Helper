import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

APP_DIR = Path(__file__).resolve().parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from src import audio_capture, board_settle


def make_pcm_chunk(amplitude: int, samples: int = 4800) -> bytes:
    """Create little-endian int16 PCM bytes with constant square-ish magnitude."""
    arr = np.full(samples, amplitude, dtype="<i2")
    return arr.tobytes()


def make_board_with_rows(row_values: list[int], size: int = 360) -> np.ndarray:
    img = np.zeros((size, size, 3), dtype=np.uint8)
    row_h = size // 6
    for r, val in enumerate(row_values):
        img[r * row_h : (r + 1) * row_h, :] = val
    return img


class TestAudioActivityBuffer(unittest.TestCase):
    def test_pcm_rms_and_silence_queries(self):
        buf = audio_capture.AudioActivityBuffer(max_entries=100)
        self.assertEqual(buf.silence_duration(10.0, 10.0), 0.0)
        self.assertIsNone(buf.last_sound_time(10.0))

        rms_silent = buf.push_pcm(make_pcm_chunk(0), now=1.0)
        self.assertEqual(rms_silent, 0.0)
        self.assertAlmostEqual(buf.silence_duration(1.5, 10.0), 0.5)

        rms_loud = buf.push_pcm(make_pcm_chunk(80), now=2.0)
        self.assertAlmostEqual(rms_loud, 80.0, places=2)
        self.assertEqual(buf.last_sound_time(10.0), 2.0)
        self.assertTrue(buf.had_sound_since(1.9, 10.0))
        self.assertFalse(buf.had_sound_since(2.1, 10.0))

        buf.push_pcm(make_pcm_chunk(0), now=2.6)
        self.assertAlmostEqual(buf.silence_duration(2.6, 10.0), 0.6, places=2)

    def test_connect_with_retry_handles_early_eof_until_dummy_byte(self):
        import socket

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        server.listen(5)
        attempts = [0]
        expected_pcm = make_pcm_chunk(42, samples=16)

        def _serve():
            try:
                while attempts[0] < 3:
                    conn, _ = server.accept()
                    attempts[0] += 1
                    if attempts[0] <= 2:
                        # Simulate ADB forward closing immediately before scrcpy-server binds
                        conn.close()
                    else:
                        conn.sendall(b"\x00" + expected_pcm)
                        time.sleep(0.1)
                        conn.close()
            finally:
                server.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()

        monitor = audio_capture.ScrcpyAudioMonitor(lambda: None)
        sock = monitor._connect_with_retry(port, timeout=3.0)
        self.assertIsNotNone(sock)
        try:
            data = b""
            sock.settimeout(1.0)
            while len(data) < len(expected_pcm):
                chunk = sock.recv(len(expected_pcm) - len(data))
                if not chunk:
                    break
                data += chunk
            self.assertEqual(data, expected_pcm)
            self.assertEqual(attempts[0], 3)
        finally:
            sock.close()
            t.join(timeout=1.0)


class TestBoardDimmingAndAudioWait(unittest.TestCase):
    def test_row_corner_means_bright_banner_and_dimmed(self):
        bright = make_board_with_rows([110, 112, 114, 111, 108, 113])
        self.assertFalse(board_settle.is_board_dimmed_or_banner(bright))
        self.assertFalse(board_settle.is_board_fully_dimmed(bright))

        # "Just 3 more moves!" banner covers row 5 (index 4)
        banner = make_board_with_rows([110, 113, 114, 114, 50, 114])
        self.assertTrue(board_settle.is_board_dimmed_or_banner(banner))
        self.assertFalse(board_settle.is_board_fully_dimmed(banner))
        self.assertAlmostEqual(board_settle.min_row_corner_brightness(banner), 50.0, places=1)

        # Full combo / Victory dim overlay
        dimmed = make_board_with_rows([46, 47, 47, 47, 43, 47])
        self.assertTrue(board_settle.is_board_dimmed_or_banner(dimmed))
        self.assertTrue(board_settle.is_board_fully_dimmed(dimmed))

    def test_evaluate_audio_wait_states(self):
        buf = audio_capture.AudioActivityBuffer()

        # Normal move: SFX burst then quiet window
        buf.push_rms(90.0, now=1.0)
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 1.6), "wait")
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 1.9), "ready_quiet")

        # Disruption move: brief 0.2s dip between combo and disruption SFX stays WAIT
        buf.clear()
        buf.push_rms(85.0, now=1.0)
        buf.push_rms(4.7, now=1.2)
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 1.35, min_quiet_seconds=0.65), "wait")
        buf.push_rms(120.0, now=1.4)
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 1.9, min_quiet_seconds=0.65), "wait")
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 2.1, min_quiet_seconds=0.65), "ready_quiet")

        # Silent rejected swipe -> ready_no_sound after no_sound_timeout
        buf.clear()
        buf.push_rms(0.0, now=0.6)
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 1.5, no_sound_timeout=1.5), "wait")
        self.assertEqual(board_settle.evaluate_audio_wait(buf, 0.5, 2.1, no_sound_timeout=1.5), "ready_no_sound")

        # Hard max_wait_seconds cap
        self.assertEqual(
            board_settle.evaluate_audio_wait(buf, 0.5, 17.0, max_wait_seconds=16.0),
            "ready_timeout",
        )


class TestWaitForBoardReadyAudio(unittest.TestCase):
    def _import_match_icons(self):
        fake_adbutils = types.ModuleType("adbutils")
        fake_adbutils.AdbDevice = object

        class _DummyClient:
            def __init__(self, *a, **kw):
                pass
            def server_kill(self):
                pass
            def device_list(self):
                return []
            def device(self):
                raise RuntimeError("no device")

        fake_adbutils.AdbClient = _DummyClient
        prev = sys.modules.get("adbutils")
        if "src.match_icons" not in sys.modules:
            sys.modules["adbutils"] = fake_adbutils
        try:
            with mock.patch("time.sleep"):
                from src import match_icons
            return match_icons
        finally:
            if prev is not None:
                sys.modules["adbutils"] = prev
            else:
                sys.modules.pop("adbutils", None)

    def _make_fake_monitor(self, running=True):
        buf = audio_capture.AudioActivityBuffer()
        return types.SimpleNamespace(buffer=buf, is_running=running)

    def test_happy_path_single_capture(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor()
        bright = make_board_with_rows([110] * 6)
        stop_event = threading.Event()

        with (
            mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
            mock.patch.object(match_icons.adb_utils, "get_new_screenshot", return_value=bright) as mock_cap,
            mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
            mock.patch.object(match_icons.adb_utils, "crop_board", return_value=bright),
            mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
            mock.patch.object(match_icons.board_settle, "evaluate_audio_wait", return_value="ready_quiet"),
        ):
            img, on_stage, elapsed, caps = match_icons.wait_for_board_ready_audio(
                stop_event, [], [], False, source="loop"
            )
        self.assertTrue(on_stage)
        self.assertEqual(caps, 1)
        self.assertEqual(mock_cap.call_count, 1)
        self.assertIs(img, bright)

    def test_stale_frame_guard_discards_and_recaptures(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor()
        frame1 = make_board_with_rows([110] * 6)
        frame2 = make_board_with_rows([112] * 6)
        stop_event = threading.Event()
        cap_calls = [0]

        def fake_cap(local_save=None):
            cap_calls[0] += 1
            if cap_calls[0] == 1:
                # Late disruption SFX fires while PNG #1 is downloading!
                monitor.buffer.push_rms(110.0, now=time.monotonic())
                return frame1
            return frame2

        with (
            mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
            mock.patch.object(match_icons.adb_utils, "get_new_screenshot", side_effect=fake_cap),
            mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
            mock.patch.object(match_icons.adb_utils, "crop_board", side_effect=lambda im: im),
            mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
            mock.patch.object(match_icons.board_settle, "evaluate_audio_wait", return_value="ready_quiet"),
        ):
            img, on_stage, _, caps = match_icons.wait_for_board_ready_audio(
                stop_event, [], [], False, source="loop"
            )
        self.assertTrue(on_stage)
        self.assertEqual(caps, 2)
        self.assertIs(img, frame2)

    def test_banner_frame_retries_and_caps_at_max_retries(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor()
        banner = make_board_with_rows([110, 112, 112, 112, 50, 112])
        clear = make_board_with_rows([112] * 6)
        stop_event = threading.Event()

        # Case 1: banner clears on 2nd frame
        with (
            mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
            mock.patch.object(match_icons.adb_utils, "get_new_screenshot", side_effect=[banner, clear]),
            mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
            mock.patch.object(match_icons.adb_utils, "crop_board", side_effect=lambda im: im),
            mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
            mock.patch.object(match_icons.board_settle, "evaluate_audio_wait", return_value="ready_quiet"),
            mock.patch.object(stop_event, "wait", return_value=False),
        ):
            img, on_stage, _, caps = match_icons.wait_for_board_ready_audio(
                stop_event, [], [], False, source="loop"
            )
        self.assertTrue(on_stage)
        self.assertEqual(caps, 2)
        self.assertIs(img, clear)

        # Case 2: persistent dim stops after AUDIO_DIM_MAX_RETRIES (3 retries -> 4 captures)
        with (
            mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
            mock.patch.object(match_icons.adb_utils, "get_new_screenshot", return_value=banner),
            mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
            mock.patch.object(match_icons.adb_utils, "crop_board", side_effect=lambda im: im),
            mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
            mock.patch.object(match_icons.board_settle, "evaluate_audio_wait", return_value="ready_quiet"),
            mock.patch.object(stop_event, "wait", return_value=False),
        ):
            _, on_stage, _, caps = match_icons.wait_for_board_ready_audio(
                stop_event, [], [], False, source="loop"
            )
        self.assertTrue(on_stage)
        self.assertEqual(caps, board_settle.AUDIO_DIM_MAX_RETRIES + 1)

    def test_disconnected_monitor_returns_none_for_visual_fallback(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor(running=False)
        stop_event = threading.Event()

        with mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor):
            res = match_icons.wait_for_board_ready_audio(stop_event, [], [], False, source="loop")
        self.assertIsNone(res)

    def test_enemy_statused_bypasses_audio_and_uses_visual_settle(self):
        match_icons = self._import_match_icons()
        bright = make_board_with_rows([110] * 6)
        stop_event = threading.Event()

        with (
            mock.patch.object(match_icons.custom_utils, "is_audio_settle_enabled", return_value=True),
            mock.patch.object(match_icons.custom_utils, "is_enemy_statused", return_value=True),
            mock.patch.object(match_icons.custom_utils, "is_fast_swipe", return_value=True),
            mock.patch.object(match_icons.custom_utils, "is_meowth_stage", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
            mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
            mock.patch.object(match_icons, "wait_for_board_ready_audio") as mock_audio,
            mock.patch.object(match_icons.adb_utils, "get_new_screenshot", return_value=bright),
            mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
            mock.patch.object(match_icons.adb_utils, "crop_board", return_value=bright),
            mock.patch.object(match_icons.current_run, "last_swipe_timer", None),
            mock.patch.object(match_icons.current_run, "last_swiped_board_crop", None),
        ):
            img, on_stage, _, polls = match_icons.wait_for_board_ready(
                stop_event, [], [], False, source="loop"
            )
        mock_audio.assert_not_called()
        self.assertTrue(on_stage)
        self.assertEqual(polls, 1)
        self.assertIs(img, bright)

    def test_enemy_statused_toggled_mid_wait_returns_none(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor(running=True)
        stop_event = threading.Event()

        with (
            mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
            mock.patch.object(match_icons.custom_utils, "is_enemy_statused", return_value=True),
        ):
            res = match_icons.wait_for_board_ready_audio(stop_event, [], [], False, source="loop")
        self.assertIsNone(res)

    def test_audio_settle_uses_countdown_adjusted_delays(self):
        match_icons = self._import_match_icons()
        monitor = self._make_fake_monitor()
        bright = make_board_with_rows([110] * 6)
        stop_event = threading.Event()

        for countdown, expected_quiet, expected_timeout in (
            (1, board_settle.AUDIO_MIN_QUIET_SECONDS + board_settle.AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS, max(board_settle.AUDIO_NO_SOUND_TIMEOUT, board_settle.AUDIO_MIN_QUIET_SECONDS + board_settle.AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS)),
            (2, board_settle.AUDIO_MIN_QUIET_SECONDS, board_settle.AUDIO_NO_SOUND_TIMEOUT),
            (None, board_settle.AUDIO_MIN_QUIET_SECONDS, board_settle.AUDIO_NO_SOUND_TIMEOUT),
        ):
            with (
                mock.patch.object(match_icons, "ensure_audio_monitor_started", return_value=monitor),
                mock.patch.object(match_icons.adb_utils, "get_new_screenshot", return_value=bright),
                mock.patch.object(match_icons.adb_utils, "has_icon_match", return_value=True),
                mock.patch.object(match_icons.adb_utils, "crop_board", return_value=bright),
                mock.patch.object(match_icons.custom_utils, "is_check_drops_enabled", return_value=False),
                mock.patch.object(match_icons.custom_utils, "is_tapper_active", return_value=False),
                mock.patch.object(match_icons.custom_utils, "is_meowth_stage", return_value=False),
                mock.patch.object(match_icons.current_run, "disruption_countdown", countdown),
                mock.patch.object(match_icons.board_settle, "evaluate_audio_wait", return_value="ready_quiet") as mock_eval,
            ):
                img, on_stage, _, caps = match_icons.wait_for_board_ready_audio(
                    stop_event, [], [], False, source="loop"
                )
            self.assertTrue(on_stage)
            self.assertEqual(caps, 1)
            self.assertIs(img, bright)
            self.assertAlmostEqual(mock_eval.call_args.kwargs["min_quiet_seconds"], expected_quiet)
            self.assertAlmostEqual(mock_eval.call_args.kwargs["no_sound_timeout"], expected_timeout)


class TestDisruptionCountdownAndDelays(unittest.TestCase):
    def _import_adb_utils(self):
        fake_adbutils = types.ModuleType("adbutils")
        fake_adbutils.AdbDevice = object

        class _DummyClient:
            def __init__(self, *a, **kw):
                pass
            def server_kill(self):
                pass
            def device_list(self):
                return []
            def device(self):
                raise RuntimeError("no device")

        fake_adbutils.AdbClient = _DummyClient
        prev = sys.modules.get("adbutils")
        if "src.adb_utils" not in sys.modules:
            sys.modules["adbutils"] = fake_adbutils
        try:
            with mock.patch("time.sleep"):
                from src import adb_utils
            return adb_utils
        finally:
            if prev is not None:
                sys.modules["adbutils"] = prev
            else:
                sys.modules.pop("adbutils", None)

    def _make_countdown_pill_image(self, text: str, text_color=(15, 15, 15)):
        import cv2

        img = np.full((90, 120, 3), (80, 140, 180), dtype=np.uint8)
        cv2.ellipse(img, (60, 45), (42, 34), 0, 0, 360, (255, 255, 255), -1)
        font = cv2.FONT_HERSHEY_DUPLEX
        scale = 1.4 if len(text) == 1 else 1.15
        thickness = 3
        (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
        tx = 60 - tw // 2
        ty = 45 + th // 2
        cv2.putText(img, text, (tx, ty), font, scale, text_color, thickness, cv2.LINE_AA)
        return img

    def test_is_disruption_imminent_and_delay_helpers(self):
        for cd in (None, 3, 2):
            self.assertFalse(board_settle.is_disruption_imminent(cd))
            q, t = board_settle.get_audio_settle_delays(is_meowth=False, disruption_countdown=cd)
            self.assertAlmostEqual(q, board_settle.AUDIO_MIN_QUIET_SECONDS)
            self.assertAlmostEqual(t, board_settle.AUDIO_NO_SOUND_TIMEOUT)
            qm, tm = board_settle.get_audio_settle_delays(is_meowth=True, disruption_countdown=cd)
            self.assertAlmostEqual(qm, board_settle.AUDIO_MEOWTH_MIN_QUIET_SECONDS)
            self.assertAlmostEqual(tm, board_settle.AUDIO_NO_SOUND_TIMEOUT)
            init, vq, fast_exit = board_settle.get_visual_settle_params(is_meowth=False, fast_swipe=True, disruption_countdown=cd)
            self.assertAlmostEqual(init, board_settle.FAST_SWIPE_INITIAL_DELAY_SECONDS)
            self.assertAlmostEqual(vq, board_settle.FAST_SWIPE_MIN_QUIET_SECONDS)
            self.assertTrue(fast_exit)

        for cd in (1, 0):
            self.assertTrue(board_settle.is_disruption_imminent(cd))
            q, t = board_settle.get_audio_settle_delays(is_meowth=False, disruption_countdown=cd)
            expected_q = board_settle.AUDIO_MIN_QUIET_SECONDS + board_settle.AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS
            self.assertAlmostEqual(q, expected_q)
            self.assertAlmostEqual(t, max(board_settle.AUDIO_NO_SOUND_TIMEOUT, expected_q))

            qm, tm = board_settle.get_audio_settle_delays(is_meowth=True, disruption_countdown=cd)
            expected_qm = board_settle.AUDIO_MEOWTH_MIN_QUIET_SECONDS + board_settle.AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS
            self.assertAlmostEqual(qm, expected_qm)
            self.assertAlmostEqual(tm, max(board_settle.AUDIO_NO_SOUND_TIMEOUT, expected_qm))

            init, vq, fast_exit = board_settle.get_visual_settle_params(is_meowth=False, fast_swipe=True, disruption_countdown=cd)
            self.assertAlmostEqual(init, board_settle.FAST_SWIPE_INITIAL_DELAY_SECONDS)
            self.assertAlmostEqual(vq, board_settle.FAST_SWIPE_MIN_QUIET_SECONDS + board_settle.VISUAL_DISRUPTION_EXTRA_QUIET_SECONDS)
            self.assertFalse(fast_exit)

            init_d, vq_d, fast_exit_d = board_settle.get_visual_settle_params(is_meowth=False, fast_swipe=False, disruption_countdown=cd)
            self.assertAlmostEqual(init_d, board_settle.DEFAULT_INITIAL_DELAY_SECONDS)
            self.assertAlmostEqual(vq_d, board_settle.DEFAULT_MIN_QUIET_SECONDS + board_settle.VISUAL_DISRUPTION_EXTRA_QUIET_SECONDS)
            self.assertFalse(fast_exit_d)

            init_m, vq_m, fast_exit_m = board_settle.get_visual_settle_params(is_meowth=True, fast_swipe=True, disruption_countdown=cd)
            self.assertAlmostEqual(init_m, board_settle.MEOWTH_INITIAL_DELAY_SECONDS)
            self.assertAlmostEqual(vq_m, board_settle.MEOWTH_MIN_QUIET_SECONDS + board_settle.VISUAL_DISRUPTION_EXTRA_QUIET_SECONDS)
            self.assertFalse(fast_exit_m)

    def test_ocr_countdown_pill_reads_dark_red_and_double_digits(self):
        adb_utils = self._import_adb_utils()
        cases = [
            ("1", (15, 15, 15), 1),
            ("2", (15, 15, 15), 2),
            ("3", (20, 20, 220), 3),
            ("10", (15, 15, 15), 10),
        ]
        for text, color, expected in cases:
            img = self._make_countdown_pill_image(text, text_color=color)
            val = adb_utils._ocr_countdown_pill(img, (0, 0, 120, 90))
            self.assertEqual(val, expected, f"Failed for text={text!r}, color={color}")

    def test_ocr_countdown_pill_skips_tesseract_when_no_pill(self):
        adb_utils = self._import_adb_utils()
        no_pill = np.full((90, 120, 3), (80, 140, 180), dtype=np.uint8)
        with mock.patch.object(adb_utils.pytesseract, "image_to_string") as mock_ocr:
            val = adb_utils._ocr_countdown_pill(no_pill, (0, 0, 120, 90))
        self.assertIsNone(val)
        mock_ocr.assert_not_called()

    def test_get_disruption_countdown_uses_cache(self):
        adb_utils = self._import_adb_utils()
        img = self._make_countdown_pill_image("2")
        fake_screen = types.SimpleNamespace(get_position=lambda name: (0, 0, 120, 90) if name == "Countdown" else None)

        with (
            mock.patch.object(adb_utils, "get_screen", return_value=fake_screen),
            mock.patch.object(adb_utils.current_run, "last_countdown_crop", None),
            mock.patch.object(adb_utils.current_run, "last_countdown_ocr_value", None),
            mock.patch.object(adb_utils, "_ocr_countdown_pill", return_value=2) as mock_ocr,
        ):
            first = adb_utils.get_disruption_countdown(img, use_cache=True)
            second = adb_utils.get_disruption_countdown(img, use_cache=True)
        self.assertEqual(first, 2)
        self.assertEqual(second, 2)
        self.assertEqual(mock_ocr.call_count, 1)


class TestThreadSafeShutdownAndLogging(unittest.TestCase):
    def test_audio_monitor_stop_interrupts_reader_loop_quickly(self):
        import socket

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        server.listen(1)

        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.connect(("127.0.0.1", port))
        peer, _ = server.accept()
        server.close()

        client.settimeout(0.5)
        monitor = audio_capture.ScrcpyAudioMonitor(lambda: None)
        monitor._sock = client
        monitor._running = True
        monitor._stop_event.clear()
        monitor._thread = threading.Thread(
            target=monitor._reader_loop,
            args=(client,),
            daemon=True,
        )
        monitor._thread.start()
        time.sleep(0.05)

        t0 = time.monotonic()
        monitor.stop()
        elapsed = time.monotonic() - t0
        peer.close()

        self.assertFalse(monitor.is_running)
        self.assertLess(elapsed, 0.5)

    def test_log_handler_marshals_to_ui_thread_and_coalesces(self):
        import logging
        from src import log_utils

        scheduled = []
        direct_widget_calls = []

        class _FakeWidget:
            def after(self, delay_ms, fn):
                scheduled.append((delay_ms, fn, threading.get_ident()))
            def delete(self, *args):
                direct_widget_calls.append(("delete", threading.get_ident()))
            def insert(self, *args):
                direct_widget_calls.append(("insert", threading.get_ident()))
            def see(self, *args):
                direct_widget_calls.append(("see", threading.get_ident()))

        main_ident = threading.get_ident()
        handler = log_utils.LogHandler(_FakeWidget(), max_lines=10, poll_interval_ms=50)
        # Poll timer started on main thread during __init__
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0][0], 50)
        self.assertEqual(scheduled[0][2], main_ident)

        def _emit_from_bg():
            for i in range(5):
                rec = logging.LogRecord("t", logging.INFO, "f.py", 1, f"msg {i}", (), None)
                handler.emit(rec)

        t = threading.Thread(target=_emit_from_bg)
        t.start()
        t.join(timeout=2.0)

        # Background thread must make ZERO calls to Tk widget (not even .after!)
        self.assertEqual(direct_widget_calls, [])
        self.assertEqual(len(scheduled), 1)

        # First main-thread poll flushes all 5 coalesced messages and reschedules
        scheduled[0][1]()
        self.assertEqual(len(direct_widget_calls), 3)
        self.assertEqual(len(scheduled), 2)

        # Second poll with no new logs skips touching the widget
        scheduled[1][1]()
        self.assertEqual(len(direct_widget_calls), 3)
        self.assertEqual(len(scheduled), 3)


if __name__ == "__main__":
    unittest.main()
