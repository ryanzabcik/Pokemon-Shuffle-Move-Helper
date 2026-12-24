import sys
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

APP_DIR = Path(__file__).resolve().parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from src import board_settle
from src.board_settle import BoardSettleTracker, SettleDecision


def make_board_img(base_val: int = 80, size: int = 192) -> np.ndarray:
    """Create a synthetic BGR 6x6 board image with a uniform background value."""
    return np.full((size, size, 3), base_val, dtype=np.uint8)


def paint_cell(img: np.ndarray, row: int, col: int, val: int) -> np.ndarray:
    """Return a copy of img with one cell filled with a new value."""
    out = img.copy()
    cell = out.shape[0] // 6
    out[row * cell : (row + 1) * cell, col * cell : (col + 1) * cell] = val
    return out


class TestBoardSettleHelpers(unittest.TestCase):
    def test_downsample_and_single_cell_diff(self):
        img_a = make_board_img(50, size=360)
        img_b = paint_cell(img_a, 2, 4, 200)

        small_a = board_settle.downsample_board_for_diff(img_a)
        small_b = board_settle.downsample_board_for_diff(img_b)
        self.assertEqual(small_a.shape, (board_settle.SETTLE_BOARD_SIZE, board_settle.SETTLE_BOARD_SIZE, 3))

        diffs = board_settle.compute_board_cell_diffs(small_a, small_b)
        self.assertEqual(diffs.shape, (36,))
        self.assertEqual(board_settle.count_moving_cells(diffs), 1)
        self.assertFalse(board_settle.is_board_stable(diffs))
        self.assertGreater(diffs[2 * 6 + 4], 100.0)
        self.assertEqual(float(diffs[0]), 0.0)

    def test_grid_border_jitter_ignored(self):
        img_a = make_board_img(100, size=192)
        img_b = img_a.copy()
        # Paint only outer 1px border of cell (1, 1) — inside CELL_BORDER_TRIM (2px)
        img_b[32, 32:64] = 255
        img_b[63, 32:64] = 255

        diffs = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(img_b),
        )
        self.assertTrue(board_settle.is_board_stable(diffs))
        self.assertLess(float(np.max(diffs)), 3.0)

    def test_sparkle_noise_below_threshold_is_stable(self):
        img_a = make_board_img(100, size=192)
        img_b = make_board_img(104, size=192)  # diff = 4 < threshold (9.0)

        diffs = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(img_b),
        )
        self.assertTrue(board_settle.is_board_stable(diffs))
        self.assertEqual(board_settle.count_moving_cells(diffs), 0)

    def test_thin_coin_glint_and_small_edge_shift_are_stable(self):
        img_a = make_board_img(80, size=192)
        img_b = img_a.copy()
        # Thin 2px bright diagonal glint across one 32x32 cell interior
        cell_x0, cell_y0 = 32, 32
        for k in range(4, 28):
            img_b[cell_y0 + k, cell_x0 + k] = (255, 255, 255)
            img_b[cell_y0 + k, cell_x0 + k + 1] = (255, 255, 255)

        diffs = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(img_b),
        )
        self.assertTrue(board_settle.is_board_stable(diffs))

    def test_equal_luminance_color_change_detected_as_motion(self):
        # BGR (200, 100, 50) vs BGR (50, 100, 120) have nearly identical grayscale
        # luminance (~94 vs ~97), but very different color (blue Pokemon -> brown rock).
        img_a = make_board_img(80, size=192)
        img_a[64:96, 64:96] = (200, 100, 50)
        img_b = img_a.copy()
        img_b[64:96, 64:96] = (50, 100, 120)

        diffs = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(img_b),
        )
        self.assertFalse(board_settle.is_board_stable(diffs))
        self.assertEqual(board_settle.count_moving_cells(diffs), 1)

    def test_mild_three_cell_pulse_stable_but_disruption_detected(self):
        img_a = make_board_img(80, size=192)
        # Simulate mild 3-cell idle pulse (~18 diff < 22.0 threshold)
        pulse = paint_cell(paint_cell(paint_cell(img_a, 0, 1, 98), 1, 2, 98), 2, 3, 98)
        diffs_pulse = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(pulse),
        )
        self.assertTrue(board_settle.is_board_stable(diffs_pulse))
        self.assertEqual(board_settle.count_moving_cells(diffs_pulse), 0)

        # Simulate real 1-cell coin disruption (~40 diff > 22.0 threshold)
        disruption = paint_cell(img_a, 3, 4, 125)
        diffs_disrupt = board_settle.compute_board_cell_diffs(
            board_settle.downsample_board_for_diff(img_a),
            board_settle.downsample_board_for_diff(disruption),
        )
        self.assertFalse(board_settle.is_board_stable(diffs_disrupt))
        self.assertEqual(board_settle.count_moving_cells(diffs_disrupt), 1)

    def test_crops_are_identical(self):
        crop_a = np.full((30, 80, 3), 120, dtype=np.uint8)
        crop_b = np.full((30, 80, 3), 121, dtype=np.uint8)
        crop_c = np.full((30, 80, 3), 180, dtype=np.uint8)
        crop_small = np.full((20, 80, 3), 120, dtype=np.uint8)

        self.assertTrue(board_settle.crops_are_identical(crop_a, crop_b))
        self.assertFalse(board_settle.crops_are_identical(crop_a, crop_c))
        self.assertFalse(board_settle.crops_are_identical(crop_a, crop_small))
        self.assertFalse(board_settle.crops_are_identical(None, crop_a))


class TestBoardSettleTracker(unittest.TestCase):
    def test_normal_motion_then_quiet_becomes_ready(self):
        pre = make_board_img(40)
        f1 = paint_cell(pre, 0, 0, 180)
        f2 = paint_cell(pre, 1, 0, 180)  # falling tile
        f3 = paint_cell(pre, 2, 0, 180)  # landed

        tracker = BoardSettleTracker(
            pre_swipe_board=pre,
            min_quiet_seconds=0.75,
            min_stable_frames=2,
            now=0.0,
        )
        self.assertEqual(tracker.update(f1, False, now=0.1), SettleDecision.WAIT)
        self.assertEqual(tracker.update(f2, False, now=0.3), SettleDecision.WAIT)
        self.assertEqual(tracker.update(f3, False, now=0.5), SettleDecision.WAIT)
        # Quiet pair starts at prev_time=0.5 -> at 0.7 only 0.2s quiet -> WAIT
        self.assertEqual(tracker.update(f3, False, now=0.7), SettleDecision.WAIT)
        # 2nd stable comparison, 0.4s quiet -> still WAIT
        self.assertEqual(tracker.update(f3, False, now=0.9), SettleDecision.WAIT)
        # Quiet reached 1.0s >= 0.75s -> READY
        self.assertEqual(tracker.update(f3, False, now=1.5), SettleDecision.READY)

    def test_boss_disruption_resets_quiet_timer(self):
        pre = make_board_img(40)
        settled = paint_cell(pre, 0, 0, 180)
        disrupted = paint_cell(settled, 3, 2, 240)  # 1-cell disruption

        tracker = BoardSettleTracker(
            pre_swipe_board=pre,
            min_quiet_seconds=0.75,
            min_stable_frames=2,
            now=0.0,
        )
        self.assertEqual(tracker.update(settled, False, now=0.1), SettleDecision.WAIT)
        self.assertEqual(tracker.update(settled, False, now=0.3), SettleDecision.WAIT)
        self.assertEqual(tracker.update(settled, False, now=0.6), SettleDecision.WAIT)
        # Disruption strikes before 0.75s quiet completes!
        self.assertEqual(tracker.update(disrupted, False, now=0.7), SettleDecision.WAIT)
        self.assertEqual(tracker.quiet_frames, 0)
        self.assertIsNone(tracker.quiet_since)
        # Needs a full new quiet window on the post-disruption board
        self.assertEqual(tracker.update(disrupted, False, now=0.9), SettleDecision.WAIT)
        self.assertEqual(tracker.update(disrupted, False, now=1.2), SettleDecision.WAIT)
        self.assertEqual(tracker.update(disrupted, False, now=1.7), SettleDecision.READY)

    def test_ignore_combo_waits_for_motion_only(self):
        pre = make_board_img(40)
        falling_a = paint_cell(pre, 0, 0, 180)
        falling_b = paint_cell(pre, 1, 0, 180)
        landed = paint_cell(pre, 2, 0, 180)

        tracker = BoardSettleTracker(
            pre_swipe_board=pre,
            ignore_combo=True,
            min_quiet_seconds=board_settle.FAST_SWIPE_MIN_QUIET_SECONDS,
            now=0.0,
        )
        # Even with is_combo_active=True, waits while tiles are falling
        self.assertEqual(tracker.update(falling_a, True, now=0.1), SettleDecision.WAIT)
        self.assertEqual(tracker.update(falling_b, True, now=0.3), SettleDecision.WAIT)
        self.assertEqual(tracker.update(landed, True, now=0.5), SettleDecision.WAIT)
        # Quiet starts at prev_time=0.5 -> at 0.7 only 0.2s quiet -> WAIT
        self.assertEqual(tracker.update(landed, True, now=0.7), SettleDecision.WAIT)
        # At 0.9, quiet elapsed = 0.4s >= 0.35s -> READY even with combo badge True
        self.assertEqual(tracker.update(landed, True, now=0.9), SettleDecision.READY)

    def test_fast_exit_on_first_quiet(self):
        pre = make_board_img(40)
        changed = paint_cell(pre, 0, 0, 180)
        settled = paint_cell(changed, 2, 2, 200)

        # Case 1: Board changed and no active combo -> READY immediately on Poll #1
        t_quick = BoardSettleTracker(
            pre_swipe_board=pre,
            fast_exit_on_first_quiet=True,
            min_quiet_seconds=board_settle.FAST_SWIPE_MIN_QUIET_SECONDS,
            now=0.0,
        )
        self.assertEqual(t_quick.update(changed, False, now=2.0), SettleDecision.READY)
        self.assertEqual(t_quick.polls, 1)

        # Case 2: Combo still active on Poll #1 -> WAIT until combo clears & board settles
        t_combo = BoardSettleTracker(
            pre_swipe_board=pre,
            fast_exit_on_first_quiet=True,
            min_quiet_seconds=board_settle.FAST_SWIPE_MIN_QUIET_SECONDS,
            now=0.0,
        )
        self.assertEqual(t_combo.update(changed, True, now=2.0), SettleDecision.WAIT)
        self.assertEqual(t_combo.update(settled, False, now=2.5), SettleDecision.WAIT)
        self.assertEqual(t_combo.update(settled, False, now=3.0), SettleDecision.READY)

        # Case 3: Board unchanged from pre-swipe on Poll #1 -> WAIT
        t_same = BoardSettleTracker(
            pre_swipe_board=pre,
            fast_exit_on_first_quiet=True,
            min_quiet_seconds=board_settle.FAST_SWIPE_MIN_QUIET_SECONDS,
            no_change_timeout=3.0,
            now=0.0,
        )
        self.assertEqual(t_same.update(pre, False, now=2.0), SettleDecision.WAIT)
        self.assertFalse(t_same.board_changed_since_swipe)

        # Case 4: Meowth / fast_exit_on_first_quiet=False requires 2 matching frames
        self.assertEqual(board_settle.FAST_SWIPE_INITIAL_DELAY_SECONDS, 2.4)
        t_two_frame = BoardSettleTracker(
            pre_swipe_board=pre,
            fast_exit_on_first_quiet=False,
            min_quiet_seconds=board_settle.MEOWTH_MIN_QUIET_SECONDS,
            now=0.0,
        )
        self.assertEqual(t_two_frame.update(changed, False, now=1.8), SettleDecision.WAIT)
        self.assertEqual(t_two_frame.update(changed, False, now=3.9), SettleDecision.READY)

    def test_rejected_swipe_fast_exit(self):
        pre = make_board_img(75)
        tracker = BoardSettleTracker(
            pre_swipe_board=pre,
            no_change_timeout=1.2,
            max_wait_seconds=15.0,
            now=0.0,
        )
        self.assertEqual(tracker.update(pre, False, now=0.2), SettleDecision.WAIT)
        self.assertEqual(tracker.update(pre, False, now=0.8), SettleDecision.WAIT)
        self.assertEqual(tracker.update(pre, False, now=1.25), SettleDecision.READY)
        self.assertFalse(tracker.board_changed_since_swipe)

    def test_tapper_pause_detection_and_reset(self):
        pre = make_board_img(40)
        falling_a = make_board_img(60)
        falling_b = make_board_img(180)
        # Frozen board with 3 glowing Mega cells
        glow1 = pre.copy()
        glow2 = paint_cell(paint_cell(paint_cell(pre, 2, 1, 220), 2, 2, 220), 2, 3, 220)

        tracker = BoardSettleTracker(
            pre_swipe_board=pre,
            tapper_enabled=True,
            now=0.0,
        )
        self.assertEqual(tracker.update(falling_a, True, now=0.1), SettleDecision.WAIT)
        # Entire board changed -> WAIT (not a tapper pause)
        self.assertEqual(tracker.update(falling_b, True, now=0.3), SettleDecision.WAIT)
        self.assertEqual(tracker.tapper_stable_frames, 0)
        # Now board is frozen except 3 glowing cells
        self.assertEqual(tracker.update(glow1, True, now=0.5), SettleDecision.WAIT)
        self.assertEqual(tracker.update(glow2, True, now=0.7), SettleDecision.WAIT)
        self.assertEqual(tracker.update(glow1, True, now=0.9), SettleDecision.CHECK_TAPPER)

        tracker.reset_after_tapper(now=1.0)
        self.assertIsNone(tracker.prev_small)
        self.assertEqual(tracker.tapper_stable_frames, 0)
        self.assertEqual(tracker.update(falling_a, True, now=1.1), SettleDecision.WAIT)

    def test_safety_caps_prevent_infinite_wait(self):
        pre = make_board_img(40)
        alt_a = make_board_img(20)
        alt_b = make_board_img(220)
        flicker_a = paint_cell(pre, 0, 0, 20)
        flicker_b = paint_cell(pre, 0, 0, 220)

        # Max wait cap during endless combo
        t_combo = BoardSettleTracker(pre_swipe_board=pre, max_wait_seconds=3.0, now=0.0)
        t_combo.update(alt_a, True, now=0.5)
        self.assertEqual(t_combo.update(alt_b, True, now=2.5), SettleDecision.WAIT)
        self.assertEqual(t_combo.update(alt_a, True, now=3.1), SettleDecision.READY)

        # Regression: heavy whole-board motion (moving=36) on Poll #2 MUST NOT
        # prematurely trigger max_post_combo_wait_seconds.
        t_heavy = BoardSettleTracker(
            pre_swipe_board=pre,
            max_wait_seconds=16.0,
            max_post_combo_wait_seconds=3.5,
            now=0.0,
        )
        self.assertEqual(t_heavy.update(alt_a, False, now=1.8), SettleDecision.WAIT)
        self.assertEqual(t_heavy.update(alt_b, False, now=4.5), SettleDecision.WAIT)
        self.assertEqual(t_heavy.last_moving_cells, 36)
        # Even on Poll #3 with heavy motion, waits until max_wait_seconds
        self.assertEqual(t_heavy.update(alt_a, False, now=7.0), SettleDecision.WAIT)
        self.assertEqual(t_heavy.update(alt_b, False, now=16.1), SettleDecision.READY)

        # Minor 1-2 cell idle flicker after combo DOES trigger post-combo cap when polls >= 3
        t_post = BoardSettleTracker(
            pre_swipe_board=pre,
            max_wait_seconds=16.0,
            max_post_combo_wait_seconds=2.0,
            now=0.0,
        )
        t_post.update(flicker_a, True, now=1.0)
        t_post.update(flicker_b, True, now=2.0)  # last_combo_at = 2.0
        self.assertEqual(t_post.update(flicker_a, False, now=3.5), SettleDecision.WAIT)
        self.assertEqual(t_post.update(flicker_b, False, now=4.1), SettleDecision.READY)


class TestOcrAndVectorizedMatching(unittest.TestCase):
    def test_ocr_pill_digits_skips_blank_mask(self):
        import importlib
        import types

        # Avoid triggering update_adb_connection on import by checking existing or mocking
        fake_adb_cmds = types.ModuleType("src.adb_commands")
        for fn in (
            "adb_run_screenshot",
            "adb_run_screenshot_cv2",
            "adb_run_swipe",
            "adb_run_tap",
            "configure_screen_for_resolution",
            "update_adb_connection",
        ):
            setattr(fake_adb_cmds, fn, lambda *a, **kw: None)

        prev_mod = sys.modules.get("src.adb_commands")
        sys.modules["src.adb_commands"] = fake_adb_cmds
        try:
            if "src.adb_utils" in sys.modules:
                adb_utils = sys.modules["src.adb_utils"]
            else:
                adb_utils = importlib.import_module("src.adb_utils")
            # Dark image with yellow-ish digits (no white pixels -> white_mask is blank)
            img = np.full((60, 120, 3), 20, dtype=np.uint8)
            cv2.putText(img, "5", (40, 48), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 220, 255), 4)
            with mock.patch.object(adb_utils.pytesseract, "image_to_string", return_value="5") as mock_ocr:
                res = adb_utils._ocr_pill_digits(img, (0, 0, 120, 60), allow_colon=False)
                self.assertEqual(res, "5")
                # Should skip the 3 blank white_mask PSM attempts and succeed on first Otsu call
                self.assertEqual(mock_ocr.call_count, 1)
        finally:
            if prev_mod is not None:
                sys.modules["src.adb_commands"] = prev_mod
            else:
                sys.modules.pop("src.adb_commands", None)

    def test_vectorized_cosine_matches_reference(self):
        from types import SimpleNamespace
        from src.embed import loaded_embedder
        from src import match_icons, classes

        rng = np.random.default_rng(42)
        icons_list = []
        raw_imgs = []
        for idx in range(5):
            img = rng.integers(0, 255, (128, 128, 3), dtype=np.uint8)
            raw_imgs.append(img)
            embed = loaded_embedder.create_embed_from_np(img)
            vec = np.asarray(embed.embedding, dtype=np.float32)
            vec = vec / (np.linalg.norm(vec) + 1e-12)
            fake_ci = SimpleNamespace(image=img, embed=embed, embed_vec=vec)
            fake_icon = SimpleNamespace(name=f"Icon_{idx}", images_list=[fake_ci])
            icons_list.append(fake_icon)

        # Query with each icon image plus a blended image
        query_cells = raw_imgs + [cv2.addWeighted(raw_imgs[0], 0.7, raw_imgs[3], 0.3, 0)]
        match_icons._icon_matrix_cache.clear()
        vec_matches = match_icons.match_cells_vectorized(query_cells, icons_list, has_barriers=False)

        self.assertEqual(len(vec_matches), len(query_cells))
        for cell, vm in zip(query_cells, vec_matches):
            cell_embed = loaded_embedder.create_embed_from_np(cell)
            best_ref = max(
                (classes.Match(cell, cell_embed, ic) for ic in icons_list),
                key=lambda m: m.cosine_similarity,
            )
            self.assertEqual(vm.name, best_ref.name)
            self.assertAlmostEqual(vm.cosine_similarity, best_ref.cosine_similarity, places=4)

    def test_sliced_board_cells_are_accepted_by_mediapipe(self):
        from types import SimpleNamespace
        from src.embed import loaded_embedder
        from src import custom_utils, match_icons

        rng = np.random.default_rng(7)
        board = rng.integers(0, 255, (768, 768, 3), dtype=np.uint8)
        cells = custom_utils.make_cell_list_from_img(board, cell_size=128)
        self.assertEqual(len(cells), 36)
        self.assertTrue(all(c.flags["C_CONTIGUOUS"] for c in cells))

        ref_img = cells[0].copy()
        embed = loaded_embedder.create_embed_from_np(ref_img)
        vec = np.asarray(embed.embedding, dtype=np.float32)
        vec = vec / (np.linalg.norm(vec) + 1e-12)
        icons_list = [SimpleNamespace(name="Icon_0", images_list=[SimpleNamespace(image=ref_img, embed=embed, embed_vec=vec)])]

        match_icons._icon_matrix_cache.clear()
        matches = match_icons.match_cells_vectorized(cells, icons_list, has_barriers=False)
        self.assertEqual(len(matches), 36)
        self.assertAlmostEqual(matches[0].cosine_similarity, 1.0, places=4)


class TestAdbMultiDisplayCapture(unittest.TestCase):
    def _load_adb_commands_with_mock_shell(self):
        import importlib
        import struct
        import types

        # Load real adb_commands without triggering a slow server restart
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
        sys.modules["adbutils"] = fake_adbutils
        try:
            if "src.match_icons" not in sys.modules:
                # Follow app/main.py's import order (match_icons -> custom_utils -> adb_utils -> adb_commands)
                with mock.patch("time.sleep"):
                    importlib.import_module("src.match_icons")
            sys.modules.pop("src.adb_commands", None)
            with mock.patch("time.sleep"):
                adb_commands = importlib.import_module("src.adb_commands")
        finally:
            if prev is not None:
                sys.modules["adbutils"] = prev
            else:
                sys.modules.pop("adbutils", None)
        return adb_commands, struct

    def test_raw_screencap_headers_and_display_id(self):
        from types import SimpleNamespace
        adb_commands, struct = self._load_adb_commands_with_mock_shell()

        w, h = 8, 6
        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        rgba[..., 0] = 200  # R
        rgba[..., 1] = 100  # G
        rgba[..., 2] = 50   # B
        rgba[..., 3] = 255  # A
        calls = []

        for header_len in (12, 16):
            header = struct.pack("<III", w, h, 1) + (b"\x00" * (header_len - 12))
            payload = header + rgba.tobytes()

            def fake_shell(cmd, encoding=None, _p=payload):
                calls.append((cmd, encoding))
                return _p

            with mock.patch.object(adb_commands.current_run, "adb_device", SimpleNamespace(shell=fake_shell)):
                img = adb_commands._capture_raw_screencap_bgr("4619827259835644672")
            self.assertIsNotNone(img)
            self.assertEqual(img.shape, (h, w, 3))
            # RGBA (200, 100, 50) -> BGR (50, 100, 200)
            self.assertEqual(tuple(int(v) for v in img[0, 0]), (50, 100, 200))
            self.assertEqual(calls[-1], (["screencap", "-d", "4619827259835644672"], None))

    def test_png_screencap_with_display_id(self):
        from types import SimpleNamespace
        adb_commands, _ = self._load_adb_commands_with_mock_shell()

        expected = np.full((6, 8, 3), (30, 90, 150), dtype=np.uint8)
        ok, buf = cv2.imencode(".png", expected)
        self.assertTrue(ok)
        calls = []

        def fake_shell(cmd, encoding=None):
            calls.append((cmd, encoding))
            return buf.tobytes()

        with mock.patch.object(adb_commands.current_run, "adb_device", SimpleNamespace(shell=fake_shell)):
            img = adb_commands._capture_png_screencap_bgr("12345")
        self.assertIsNotNone(img)
        self.assertTrue(np.array_equal(img, expected))
        self.assertEqual(calls[-1], (["screencap", "-p", "-d", "12345"], None))

    def test_discover_png_display_skips_black_and_never_uses_raw(self):
        from types import SimpleNamespace
        adb_commands, _ = self._load_adb_commands_with_mock_shell()

        black = np.zeros((6, 8, 3), dtype=np.uint8)
        bright = np.full((6, 8, 3), (40, 80, 120), dtype=np.uint8)
        _, black_png = cv2.imencode(".png", black)
        _, bright_png = cv2.imencode(".png", bright)
        calls = []

        def fake_shell(cmd, encoding=None):
            calls.append(cmd)
            if isinstance(cmd, str) and "SurfaceFlinger" in cmd:
                return "Display 1111 (HWC display 0)\nDisplay 2222 (HWC display 1)\n"
            if cmd == ["screencap", "-p"]:
                return black_png.tobytes()
            if cmd == ["screencap", "-p", "-d", "1111"]:
                return black_png.tobytes()
            if cmd == ["screencap", "-p", "-d", "2222"]:
                return bright_png.tobytes()
            raise AssertionError(f"Unexpected shell command: {cmd!r}")

        with mock.patch.object(adb_commands.current_run, "adb_device", SimpleNamespace(shell=fake_shell)):
            img = adb_commands._discover_png_display_cv2()
        self.assertIsNotNone(img)
        self.assertTrue(np.array_equal(img, bright))
        self.assertEqual(adb_commands._active_real_display_id, "2222")
        self.assertEqual(adb_commands._active_display_id, 1)
        self.assertIs(adb_commands._use_raw_screencap, False)
        self.assertNotIn(["screencap"], calls)


if __name__ == "__main__":
    unittest.main()
