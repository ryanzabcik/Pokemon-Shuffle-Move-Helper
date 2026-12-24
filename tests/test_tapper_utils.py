import importlib.util
import logging
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

APP_DIR = Path(__file__).resolve().parent.parent / "app"


def _load_tapper_utils():
    custom_utils_stub = types.ModuleType("src.custom_utils")

    def coordinates_to_index(row, column, width=6, start_at_1=True):
        if start_at_1:
            return ((int(row) - 1) * width) + (int(column) - 1)
        return (int(row) * width) + int(column)

    custom_utils_stub.coordinates_to_index = coordinates_to_index

    log_utils_stub = types.ModuleType("src.log_utils")
    logger = logging.getLogger("test_tapper_utils")
    logger.addHandler(logging.NullHandler())
    log_utils_stub.get_logger = lambda: logger

    src_stub = types.ModuleType("src")
    src_stub.custom_utils = custom_utils_stub
    src_stub.log_utils = log_utils_stub

    module_path = APP_DIR / "src" / "tapper_utils.py"
    spec = importlib.util.spec_from_file_location("tapper_utils_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(
        sys.modules,
        {
            "src": src_stub,
            "src.custom_utils": custom_utils_stub,
            "src.log_utils": log_utils_stub,
        },
    ):
        spec.loader.exec_module(module)
    return module


tapper_utils = _load_tapper_utils()


def make_unique_board():
    return [f"U{i}" for i in range(36)]


def score_indices(board, indices, shape):
    replacement_list, _ = tapper_utils.replace_strings_with_numbers(board)
    matrix = np.array(replacement_list).reshape((6, 6))
    points = [divmod(idx, 6) for idx in indices]
    erased = tapper_utils.erase_shape(matrix, points, shape)
    dropped = tapper_utils.apply_gravity(erased)
    return tapper_utils.count_sequences(tapper_utils.replace_empty_spots(dropped))


class TestTapperUtils(unittest.TestCase):
    def test_single_tap_extra_match_cross(self):
        board = make_unique_board()
        # Tapping cross at (5, 3) erases (5, 2) so (4, 2) falls into (5, 2) forming a 3-match.
        board[5 * 6 + 0] = "A"
        board[5 * 6 + 1] = "A"
        board[4 * 6 + 2] = "A"

        results = tapper_utils.find_taps_to_make_extra_matches(board, shape="cross", num_points=2)
        self.assertEqual(len(results), 1)
        self.assertEqual(score_indices(board, results, "cross"), 3)

    def test_single_tap_extra_match_square(self):
        board = make_unique_board()
        # Tapping 3x3 square at (5, 3) erases (4, 2) and (5, 2) so (3, 2) falls into (5, 2).
        board[5 * 6 + 0] = "A"
        board[5 * 6 + 1] = "A"
        board[3 * 6 + 2] = "A"

        results = tapper_utils.find_taps_to_make_extra_matches(board, shape="square", num_points=1)
        self.assertEqual(len(results), 1)
        self.assertEqual(score_indices(board, results, "square"), 3)

    def test_two_taps_beat_one_tap(self):
        board = make_unique_board()
        # Pattern 1 (col 0): cross at (4, 1) erases (4, 0) so (2, 0) and (3, 0) drop onto (5, 0).
        board[2 * 6 + 0] = "A"
        board[3 * 6 + 0] = "A"
        board[5 * 6 + 0] = "A"
        # Pattern 2 (col 5): cross at (4, 4) erases (4, 5) so (2, 5) and (3, 5) drop onto (5, 5).
        board[2 * 6 + 5] = "B"
        board[3 * 6 + 5] = "B"
        board[5 * 6 + 5] = "B"

        results = tapper_utils.find_taps_to_make_extra_matches(board, shape="cross", num_points=2)
        self.assertEqual(len(results), 2)
        self.assertEqual(score_indices(board, results, "cross"), 6)

    def test_no_extra_matches_returns_empty(self):
        self.assertEqual(
            tapper_utils.find_taps_to_make_extra_matches(["Air"] * 36, shape="cross", num_points=2),
            [],
        )
        self.assertEqual(
            tapper_utils.find_taps_to_make_extra_matches(["Metal"] * 36, shape="cross", num_points=2),
            [],
        )
        self.assertEqual(
            tapper_utils.find_taps_to_make_extra_matches(make_unique_board(), shape="cross", num_points=2),
            [],
        )


if __name__ == "__main__":
    unittest.main()
