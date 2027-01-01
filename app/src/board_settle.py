"""Board stability and readiness state machine for Shuffle-Move-Helper.

Uses only the Python standard library, OpenCV, and NumPy so it can be imported
and unit-tested without ADB, MediaPipe, or Tkinter.
"""

from enum import Enum
import time
from typing import Optional

import cv2
import numpy as np

SETTLE_BOARD_SIZE = 192  # 6 x 32px cells
CELL_BORDER_TRIM = 2  # Trim grid lines -> 28x28 interior per cell
CELL_POOL_SIZE = 7  # Downsample 28x28 cell interior -> 7x7 to ignore glint/wobble
NUM_ROWS = 6
NUM_COLS = 6

CELL_MOTION_THRESHOLD = 22.0
PRE_SWIPE_CHANGE_THRESHOLD = 18.0

DEFAULT_INITIAL_DELAY_SECONDS = 1.4
MEOWTH_INITIAL_DELAY_SECONDS = 1.8
FAST_SWIPE_INITIAL_DELAY_SECONDS = 2.4

DEFAULT_MIN_QUIET_SECONDS = 0.75
MEOWTH_MIN_QUIET_SECONDS = 1.2
FAST_SWIPE_MIN_QUIET_SECONDS = 0.35
DEFAULT_MIN_STABLE_FRAMES = 1
DEFAULT_NO_CHANGE_TIMEOUT = 1.2
DEFAULT_MAX_WAIT_SECONDS = 16.0
DEFAULT_MAX_POST_COMBO_WAIT_SECONDS = 7.0
POST_COMBO_MINOR_FLICKER_MAX_CELLS = 2

TAPPER_MAX_MOVING_CELLS = 6
TAPPER_STABLE_FRAMES = 2

BOARD_DIM_CORNER_THRESHOLD = 75.0
AUDIO_ACTIVE_RMS_THRESHOLD = 10.0
AUDIO_MIN_QUIET_SECONDS = 0.85
AUDIO_MEOWTH_MIN_QUIET_SECONDS = 0.95
AUDIO_NO_SOUND_TIMEOUT = 1.5
AUDIO_MAX_WAIT_SECONDS = 16.0
AUDIO_DIM_MAX_RETRIES = 3
AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS = 1.0
VISUAL_DISRUPTION_EXTRA_QUIET_SECONDS = 0.8


class SettleDecision(Enum):
    WAIT = "wait"
    CHECK_TAPPER = "check_tapper"
    READY = "ready"


def downsample_board_for_diff(board_img: np.ndarray) -> np.ndarray:
    """Resize a cropped board image to SETTLE_BOARD_SIZE (BGR preserved) and blur."""
    if board_img.ndim == 3 and board_img.shape[2] == 4:
        img = cv2.cvtColor(board_img, cv2.COLOR_BGRA2BGR)
    else:
        img = board_img
    if img.shape[0] != SETTLE_BOARD_SIZE or img.shape[1] != SETTLE_BOARD_SIZE:
        img = cv2.resize(
            img,
            (SETTLE_BOARD_SIZE, SETTLE_BOARD_SIZE),
            interpolation=cv2.INTER_AREA,
        )
    return cv2.GaussianBlur(img, (7, 7), 0)


def compute_board_cell_diffs(
    prev_small: np.ndarray,
    curr_small: np.ndarray,
) -> np.ndarray:
    """Compute a length-36 float32 array of coarse per-cell mean absolute diffs."""
    cell_size = SETTLE_BOARD_SIZE // NUM_ROWS
    trim = CELL_BORDER_TRIM
    diffs = np.empty(NUM_ROWS * NUM_COLS, dtype=np.float32)
    idx = 0
    for r in range(NUM_ROWS):
        y0 = r * cell_size + trim
        y1 = (r + 1) * cell_size - trim
        for c in range(NUM_COLS):
            x0 = c * cell_size + trim
            x1 = (c + 1) * cell_size - trim
            prev_cell = cv2.resize(
                prev_small[y0:y1, x0:x1],
                (CELL_POOL_SIZE, CELL_POOL_SIZE),
                interpolation=cv2.INTER_AREA,
            )
            curr_cell = cv2.resize(
                curr_small[y0:y1, x0:x1],
                (CELL_POOL_SIZE, CELL_POOL_SIZE),
                interpolation=cv2.INTER_AREA,
            )
            diffs[idx] = float(np.mean(cv2.absdiff(prev_cell, curr_cell)))
            idx += 1
    return diffs


def count_moving_cells(
    cell_diffs: np.ndarray,
    threshold: float = CELL_MOTION_THRESHOLD,
) -> int:
    return int(np.count_nonzero(cell_diffs > threshold))


def is_board_stable(
    cell_diffs: np.ndarray,
    threshold: float = CELL_MOTION_THRESHOLD,
) -> bool:
    return float(np.max(cell_diffs)) <= threshold


def is_tapper_pause_candidate(
    cell_diffs: np.ndarray,
    threshold: float = CELL_MOTION_THRESHOLD,
    max_moving_cells: int = TAPPER_MAX_MOVING_CELLS,
) -> bool:
    return count_moving_cells(cell_diffs, threshold) <= max_moving_cells


def crops_are_identical(
    crop_a: Optional[np.ndarray],
    crop_b: Optional[np.ndarray],
    mean_threshold: float = 1.5,
) -> bool:
    """Return True if two HUD crop images exist, match in shape, and barely differ."""
    if crop_a is None or crop_b is None:
        return False
    if crop_a.shape != crop_b.shape or crop_a.size == 0:
        return False
    return float(np.mean(cv2.absdiff(crop_a, crop_b))) <= mean_threshold


def compute_row_corner_means(board_img: np.ndarray) -> list[float]:
    """Return the mean grayscale brightness of cell-corner patches for each of 6 rows."""
    if board_img.ndim == 3:
        if board_img.shape[2] == 4:
            gray = cv2.cvtColor(board_img, cv2.COLOR_BGRA2GRAY)
        else:
            gray = cv2.cvtColor(board_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = board_img
    bh, bw = gray.shape[:2]
    ch = bh // NUM_ROWS
    cw = bw // NUM_COLS
    cell_min = min(ch, cw)
    pad = max(1, cell_min // 40)
    patch = max(2, cell_min // 25)
    row_means: list[float] = []
    for r in range(NUM_ROWS):
        y0 = r * ch + pad
        y1 = min((r + 1) * ch, y0 + patch)
        patches = []
        for c in range(NUM_COLS):
            x0 = c * cw + pad
            x1 = min((c + 1) * cw, x0 + patch)
            patches.append(gray[y0:y1, x0:x1])
        row_means.append(float(np.mean(patches)))
    return row_means


def min_row_corner_brightness(board_img: np.ndarray) -> float:
    return min(compute_row_corner_means(board_img))


def is_board_dimmed_or_banner(
    board_img: np.ndarray,
    threshold: float = BOARD_DIM_CORNER_THRESHOLD,
) -> bool:
    """Return True if the full board is dimmed or a single row is covered by a banner."""
    return min_row_corner_brightness(board_img) < threshold


def is_board_fully_dimmed(
    board_img: np.ndarray,
    threshold: float = BOARD_DIM_CORNER_THRESHOLD,
) -> bool:
    """Return True if the entire board is dimmed (active combo / clearing / clear screen)."""
    return float(np.mean(compute_row_corner_means(board_img))) < threshold


def is_disruption_imminent(disruption_countdown: Optional[int]) -> bool:
    """Return True when the opponent disruption countdown is 0 or 1."""
    return disruption_countdown is not None and disruption_countdown <= 1


def get_audio_settle_delays(
    is_meowth: bool = False,
    disruption_countdown: Optional[int] = None,
) -> tuple[float, float]:
    """Return (min_quiet_seconds, no_sound_timeout) adjusted for imminent disruption."""
    min_quiet = AUDIO_MEOWTH_MIN_QUIET_SECONDS if is_meowth else AUDIO_MIN_QUIET_SECONDS
    no_sound_timeout = AUDIO_NO_SOUND_TIMEOUT
    if is_disruption_imminent(disruption_countdown):
        min_quiet += AUDIO_DISRUPTION_EXTRA_QUIET_SECONDS
        no_sound_timeout = max(no_sound_timeout, min_quiet)
    return min_quiet, no_sound_timeout


def get_visual_settle_params(
    is_meowth: bool = False,
    fast_swipe: bool = False,
    disruption_countdown: Optional[int] = None,
) -> tuple[float, float, bool]:
    """Return (target_initial, min_quiet_seconds, use_fast_exit) for visual settle."""
    use_fast_exit = fast_swipe and not is_meowth
    if is_meowth:
        target_initial = MEOWTH_INITIAL_DELAY_SECONDS
        min_quiet = MEOWTH_MIN_QUIET_SECONDS
    elif fast_swipe:
        target_initial = FAST_SWIPE_INITIAL_DELAY_SECONDS
        min_quiet = FAST_SWIPE_MIN_QUIET_SECONDS
    else:
        target_initial = DEFAULT_INITIAL_DELAY_SECONDS
        min_quiet = DEFAULT_MIN_QUIET_SECONDS
    if is_disruption_imminent(disruption_countdown):
        use_fast_exit = False
        min_quiet += VISUAL_DISRUPTION_EXTRA_QUIET_SECONDS
    return target_initial, min_quiet, use_fast_exit


def evaluate_audio_wait(
    buffer,
    started_at: float,
    now: float,
    min_quiet_seconds: float = AUDIO_MIN_QUIET_SECONDS,
    rms_threshold: float = AUDIO_ACTIVE_RMS_THRESHOLD,
    no_sound_timeout: float = AUDIO_NO_SOUND_TIMEOUT,
    max_wait_seconds: float = AUDIO_MAX_WAIT_SECONDS,
) -> str:
    """Evaluate audio buffer state since `started_at` -> 'wait' or 'ready_*'."""
    if (now - started_at) >= max_wait_seconds:
        return "ready_timeout"
    last_sfx = buffer.last_sound_time(rms_threshold)
    if last_sfx is None or last_sfx < started_at:
        if (now - started_at) >= no_sound_timeout:
            return "ready_no_sound"
        return "wait"
    if (now - last_sfx) >= min_quiet_seconds:
        return "ready_quiet"
    return "wait"


class BoardSettleTracker:
    """Tracks board motion and combo badge state to decide when to analyze."""

    def __init__(
        self,
        pre_swipe_board: Optional[np.ndarray] = None,
        tapper_enabled: bool = False,
        ignore_combo: bool = False,
        fast_exit_on_first_quiet: bool = False,
        min_quiet_seconds: float = DEFAULT_MIN_QUIET_SECONDS,
        min_stable_frames: int = DEFAULT_MIN_STABLE_FRAMES,
        no_change_timeout: float = DEFAULT_NO_CHANGE_TIMEOUT,
        max_wait_seconds: float = DEFAULT_MAX_WAIT_SECONDS,
        max_post_combo_wait_seconds: float = DEFAULT_MAX_POST_COMBO_WAIT_SECONDS,
        motion_threshold: float = CELL_MOTION_THRESHOLD,
        now: Optional[float] = None,
    ):
        self.tapper_enabled = tapper_enabled
        self.ignore_combo = ignore_combo
        self.fast_exit_on_first_quiet = fast_exit_on_first_quiet
        self.min_quiet_seconds = min_quiet_seconds
        self.min_stable_frames = min_stable_frames
        self.no_change_timeout = no_change_timeout
        self.max_wait_seconds = max_wait_seconds
        self.max_post_combo_wait_seconds = max_post_combo_wait_seconds
        self.motion_threshold = motion_threshold

        current_time = time.monotonic() if now is None else now
        self.pre_swipe_small: Optional[np.ndarray] = (
            downsample_board_for_diff(pre_swipe_board)
            if pre_swipe_board is not None
            else None
        )
        self.prev_small: Optional[np.ndarray] = None
        self.prev_time: Optional[float] = None
        self.started_at: float = current_time
        self.last_combo_at: Optional[float] = None
        self.quiet_since: Optional[float] = None
        self.quiet_frames: int = 0
        self.tapper_stable_frames: int = 0
        self.board_changed_since_swipe: bool = pre_swipe_board is None
        self.last_max_diff: float = 0.0
        self.last_p90_diff: float = 0.0
        self.last_moving_cells: int = 0
        self.polls: int = 0

    def reset_after_tapper(self, now: Optional[float] = None) -> None:
        current_time = time.monotonic() if now is None else now
        self.prev_small = None
        self.prev_time = None
        self.quiet_since = None
        self.quiet_frames = 0
        self.tapper_stable_frames = 0
        self.board_changed_since_swipe = True
        self.started_at = current_time

    def update(
        self,
        board_img: np.ndarray,
        is_combo_active: bool,
        now: Optional[float] = None,
    ) -> SettleDecision:
        current_time = time.monotonic() if now is None else now
        self.polls += 1
        curr_small = downsample_board_for_diff(board_img)
        effective_combo = False if self.ignore_combo else is_combo_active

        if self.pre_swipe_small is not None and not self.board_changed_since_swipe:
            pre_diffs = compute_board_cell_diffs(self.pre_swipe_small, curr_small)
            if (
                count_moving_cells(pre_diffs, PRE_SWIPE_CHANGE_THRESHOLD) >= 1
                or effective_combo
            ):
                self.board_changed_since_swipe = True

        if self.prev_small is None:
            self.prev_small = curr_small
            self.prev_time = current_time
            if (
                self.fast_exit_on_first_quiet
                and not effective_combo
                and self.board_changed_since_swipe
            ):
                return SettleDecision.READY
            if (current_time - self.started_at) >= self.max_wait_seconds:
                return SettleDecision.READY
            return SettleDecision.WAIT

        cell_diffs = compute_board_cell_diffs(self.prev_small, curr_small)
        prev_time = self.prev_time if self.prev_time is not None else current_time
        self.prev_small = curr_small
        self.prev_time = current_time
        self.last_max_diff = float(np.max(cell_diffs))
        self.last_p90_diff = float(np.percentile(cell_diffs, 90))
        self.last_moving_cells = count_moving_cells(cell_diffs, self.motion_threshold)

        if (current_time - self.started_at) >= self.max_wait_seconds:
            return SettleDecision.READY

        if effective_combo:
            self.last_combo_at = current_time
            self.quiet_since = None
            self.quiet_frames = 0
            if self.tapper_enabled and is_tapper_pause_candidate(
                cell_diffs, self.motion_threshold
            ):
                self.tapper_stable_frames += 1
                if self.tapper_stable_frames >= TAPPER_STABLE_FRAMES:
                    self.tapper_stable_frames = 0
                    return SettleDecision.CHECK_TAPPER
            else:
                self.tapper_stable_frames = 0
            return SettleDecision.WAIT

        self.tapper_stable_frames = 0
        ref_time = (
            self.last_combo_at if self.last_combo_at is not None else self.started_at
        )
        if (
            self.polls >= 3
            and self.last_moving_cells <= POST_COMBO_MINOR_FLICKER_MAX_CELLS
            and (current_time - ref_time) >= self.max_post_combo_wait_seconds
        ):
            return SettleDecision.READY

        if (
            not self.board_changed_since_swipe
            and is_board_stable(cell_diffs, self.motion_threshold)
            and (current_time - self.started_at) >= self.no_change_timeout
        ):
            return SettleDecision.READY

        if is_board_stable(cell_diffs, self.motion_threshold):
            if self.quiet_since is None:
                self.quiet_since = prev_time
            self.quiet_frames += 1
            if (
                self.quiet_frames >= self.min_stable_frames
                and (current_time - self.quiet_since) >= self.min_quiet_seconds
            ):
                return SettleDecision.READY
        else:
            self.quiet_since = None
            self.quiet_frames = 0

        return SettleDecision.WAIT
