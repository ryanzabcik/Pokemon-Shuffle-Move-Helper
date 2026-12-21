import sys
import unittest
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from src import metal_tracker


def make_board(fill="Espurr"):
    return [fill] * 36


class TestMetalTracker(unittest.TestCase):
    def test_species_helpers(self):
        self.assertTrue(metal_tracker.is_metal_name("Metal"))
        self.assertTrue(metal_tracker.is_metal_name("Metal_5"))
        self.assertTrue(metal_tracker.is_metal_name("Metal_1"))
        self.assertTrue(metal_tracker.is_metal_name("Barrier_Metal_3"))
        self.assertFalse(metal_tracker.is_metal_name("Wood"))
        self.assertFalse(metal_tracker.is_metal_name("Barrier_Espurr"))

        self.assertEqual(metal_tracker.metal_counter("Metal"), 5)
        self.assertEqual(metal_tracker.metal_counter("Barrier_Metal_4"), 4)
        self.assertIsNone(metal_tracker.metal_counter("Espurr"))

        self.assertEqual(metal_tracker.format_metal_name(5), "Metal")
        self.assertEqual(metal_tracker.format_metal_name(3), "Metal_3")
        self.assertEqual(metal_tracker.format_metal_name(2, is_barrier=True), "Barrier_Metal_2")
        self.assertEqual(metal_tracker.format_metal_name(0), "Air")

    def test_parse_board_response(self):
        species = make_board("Pikachu")
        species[0] = "Metal_4"
        frozen = ["false"] * 36
        resp = f"BOARD {','.join(species)}|{','.join(frozen)}"
        parsed = metal_tracker.parse_board_response(resp)
        self.assertEqual(parsed, species)

        ok_resp = f"OK {resp}"
        self.assertEqual(metal_tracker.parse_board_response(ok_resp), species)

        self.assertIsNone(metal_tracker.parse_board_response("ERR:move_not_applied"))
        self.assertIsNone(metal_tracker.parse_board_response("BOARD a,b,c|false,false,false"))
        self.assertIsNone(metal_tracker.parse_board_response(""))

    def test_reconcile_exact_positions(self):
        scanned = make_board()
        expected = make_board()
        scanned[6] = "Metal"
        expected[6] = "Metal_4"
        scanned[18] = "Metal"
        expected[18] = "Metal_1"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[6], "Metal_4")
        self.assertEqual(reconciled[18], "Metal_1")

    def test_reconcile_gravity_drop_after_combo(self):
        scanned = make_board()
        expected = make_board()
        # Block fell from row 1 col 2 -> row 4 col 2
        expected[1 * 6 + 2] = "Metal_3"
        scanned[4 * 6 + 2] = "Metal"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[4 * 6 + 2], "Metal_3")

    def test_reconcile_disruption_spawns_new_metal(self):
        scanned = make_board()
        expected = make_board()
        # Existing metal at row 4 col 0 stays with counter 3; disruption spawns new metal at row 1 col 0
        expected[4 * 6 + 0] = "Metal_3"
        scanned[4 * 6 + 0] = "Metal"
        scanned[1 * 6 + 0] = "Metal"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[4 * 6 + 0], "Metal_3")
        self.assertEqual(reconciled[1 * 6 + 0], "Metal")

    def test_reconcile_block_smash_removes_one(self):
        scanned = make_board()
        expected = make_board()
        # Expected two metals: row 1 (Metal_4) and row 4 (Metal_2). Block smash cleared row 4.
        expected[1 * 6 + 1] = "Metal_4"
        expected[4 * 6 + 1] = "Metal_2"
        scanned[1 * 6 + 1] = "Metal"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[1 * 6 + 1], "Metal_4")

    def test_reconcile_mixed_vanish_and_spawn(self):
        scanned = make_board()
        expected = make_board()
        # Expected: row 1 (Metal_4), row 4 (Metal_2)
        # Scanned: row 0 (new spawn), row 1 (Metal_4 stayed)
        expected[1 * 6 + 3] = "Metal_4"
        expected[4 * 6 + 3] = "Metal_2"
        scanned[0 * 6 + 3] = "Metal"
        scanned[1 * 6 + 3] = "Metal"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[1 * 6 + 3], "Metal_4")
        self.assertEqual(reconciled[0 * 6 + 3], "Metal")

    def test_reconcile_preserves_barrier_prefix(self):
        scanned = make_board()
        expected = make_board()
        expected[2 * 6 + 4] = "Metal_3"
        scanned[2 * 6 + 4] = "Barrier_Metal"

        reconciled = metal_tracker.reconcile_metal_board(scanned, expected)
        self.assertEqual(reconciled[2 * 6 + 4], "Barrier_Metal_3")

    def test_reconcile_tapper_degraded_skips_altered_col_only(self):
        scanned = make_board()
        expected = make_board()
        # Col 0 altered count (1 vs 2) -> skipped (stays Metal)
        expected[1 * 6 + 0] = "Metal_3"
        expected[4 * 6 + 0] = "Metal_2"
        scanned[4 * 6 + 0] = "Metal"
        # Col 1 untouched count (1 vs 1) -> preserved (Metal_3)
        expected[2 * 6 + 1] = "Metal_3"
        scanned[2 * 6 + 1] = "Metal"

        reconciled = metal_tracker.reconcile_metal_board(
            scanned, expected, tapper_degraded=True
        )
        self.assertEqual(reconciled[4 * 6 + 0], "Metal")
        self.assertEqual(reconciled[2 * 6 + 1], "Metal_3")

    def test_resolve_confirmed_move_calls_apply_move(self):
        pre = make_board()
        pre[30] = "Metal"
        post = make_board()
        post[30] = "Metal_4"
        calls = []

        def fake_get_board():
            calls.append("get")
            return list(pre)

        def fake_apply_move(mv):
            calls.append(f"apply:{mv}")
            return list(post)

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=list(pre),
            moves_left_int=9,
            pending_move="1,1 -> 2,1",
            pre_move_moves_left=10,
            pre_move_board=list(pre),
            last_written_board=list(pre),
            last_scan_moves_left=10,
            get_board_fn=fake_get_board,
            apply_move_fn=fake_apply_move,
        )
        self.assertTrue(clear)
        self.assertEqual(calls, ["get", "apply:1,1 -> 2,1"])
        self.assertEqual(exp[30], "Metal_4")

    def test_resolve_rejected_swipe_does_not_decrement(self):
        live = make_board()
        live[30] = "Metal_3"
        calls = []

        def fake_get_board():
            calls.append("get")
            return list(live)

        def fake_apply_move(mv):
            calls.append(f"apply:{mv}")
            return None

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=list(live),
            moves_left_int=10,
            pending_move="1,1 -> 2,1",
            pre_move_moves_left=10,
            pre_move_board=list(live),
            last_written_board=list(live),
            last_scan_moves_left=10,
            get_board_fn=fake_get_board,
            apply_move_fn=fake_apply_move,
        )
        self.assertTrue(clear)
        self.assertEqual(calls, ["get"])
        self.assertEqual(exp[30], "Metal_3")

    def test_resolve_preserves_manual_edit_in_shuffle_move(self):
        last_written = make_board()
        last_written[30] = "Metal_2"
        live_edited = make_board()
        live_edited[30] = "Metal"  # User reset counter to 5 manually in Shuffle-Move

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=make_board("Espurr"),
            moves_left_int=10,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=last_written,
            last_scan_moves_left=10,
            get_board_fn=lambda: list(live_edited),
            apply_move_fn=lambda _: None,
        )
        self.assertFalse(clear)
        self.assertEqual(exp[30], "Metal")

    def test_resolve_manual_edit_survives_confirmed_apply_move(self):
        last_written = make_board()
        last_written[30] = "Metal_2"
        live_edited = make_board()
        live_edited[30] = "Metal"  # User reset counter to 5 in Shuffle-Move before move
        # Suppose Shuffle-Move computed move based on old Metal_2 -> Metal_1
        stale_post = make_board()
        stale_post[30] = "Metal_1"

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=make_board("Espurr"),
            moves_left_int=9,
            pending_move="1,1 -> 2,1",
            pre_move_moves_left=10,
            pre_move_board=last_written,
            last_written_board=last_written,
            last_scan_moves_left=10,
            get_board_fn=lambda: list(live_edited),
            apply_move_fn=lambda _: list(stale_post),
        )
        self.assertTrue(clear)
        self.assertEqual(exp[30], "Metal_4")

    def test_resolve_manual_phone_play_decrements_once_and_no_double_decrement(self):
        last_written = make_board()
        last_written[30] = "Metal_3"

        # Case 1: User played on phone, Shuffle-Move still shows last_written_board
        exp1, clear1 = metal_tracker.resolve_expected_board(
            scanned_names=make_board(),
            moves_left_int=9,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=last_written,
            last_scan_moves_left=10,
            get_board_fn=lambda: list(last_written),
            apply_move_fn=lambda _: None,
        )
        self.assertFalse(clear1)
        self.assertEqual(exp1[30], "Metal_2")

        # Case 2: User already stepped Shuffle-Move too (board differs) -> do NOT double decrement
        user_stepped = make_board()
        user_stepped[30] = "Metal_2"
        exp2, clear2 = metal_tracker.resolve_expected_board(
            scanned_names=make_board(),
            moves_left_int=9,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=last_written,
            last_scan_moves_left=10,
            get_board_fn=lambda: list(user_stepped),
            apply_move_fn=lambda _: None,
        )
        self.assertFalse(clear2)
        self.assertEqual(exp2[30], "Metal_2")

    def test_resolve_fresh_stage_returns_none(self):
        # Case 1: Live board has only undecremented Metal (5)
        fresh_live = make_board("Espurr")
        fresh_live[10] = "Metal"
        exp1, clear1 = metal_tracker.resolve_expected_board(
            scanned_names=make_board("Metal"),
            moves_left_int=15,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=None,
            last_scan_moves_left=None,
            get_board_fn=lambda: list(fresh_live),
            apply_move_fn=lambda _: (_ for _ in ()).throw(AssertionError("Should not call apply_move")),
        )
        self.assertFalse(clear1)
        self.assertIsNone(exp1)

        # Case 2: Live board has decremented Metal_3 but belongs to an unrelated stage
        other_stage = make_board("Pikachu")
        other_stage[10] = "Metal_3"
        scan_stage = make_board("Onix")
        scan_stage[10] = "Metal"
        exp2, clear2 = metal_tracker.resolve_expected_board(
            scanned_names=scan_stage,
            moves_left_int=15,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=None,
            last_scan_moves_left=None,
            get_board_fn=lambda: list(other_stage),
            apply_move_fn=lambda _: (_ for _ in ()).throw(AssertionError("Should not call apply_move")),
        )
        self.assertFalse(clear2)
        self.assertIsNone(exp2)

    def test_resolve_cold_start_adopts_live_decremented_board(self):
        live = make_board("Espurr")
        live[0] = "Audino"
        live[30] = "Metal_3"
        scanned = make_board("Espurr")
        scanned[0] = "Audino"
        scanned[30] = "Metal"

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=scanned,
            moves_left_int=12,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=None,
            last_scan_moves_left=None,
            get_board_fn=lambda: list(live),
            apply_move_fn=lambda _: None,
        )
        self.assertFalse(clear)
        self.assertEqual(exp[30], "Metal_3")

    def test_resolve_new_stage_moves_increased_resets(self):
        prev_board = make_board("Espurr")
        prev_board[30] = "Metal_2"

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=make_board("Espurr"),
            moves_left_int=20,
            pending_move="1,1 -> 2,1",
            pre_move_moves_left=3,
            pre_move_board=prev_board,
            last_written_board=prev_board,
            last_scan_moves_left=3,
            get_board_fn=lambda: (_ for _ in ()).throw(AssertionError("Should not call get_board")),
            apply_move_fn=lambda _: (_ for _ in ()).throw(AssertionError("Should not call apply_move")),
        )
        self.assertTrue(clear)
        self.assertIsNone(exp)

    def test_resolve_manual_play_unreadable_moves_decrements_on_board_change(self):
        last_written = make_board("Espurr")
        last_written[30] = "Metal_4"
        scanned = make_board("Espurr")
        scanned[30] = "Metal"
        scanned[0] = "Audino"
        scanned[1] = "Audino"
        scanned[2] = "Audino"

        exp, clear = metal_tracker.resolve_expected_board(
            scanned_names=scanned,
            moves_left_int=-1,
            pending_move=None,
            pre_move_moves_left=None,
            pre_move_board=None,
            last_written_board=last_written,
            last_scan_moves_left=None,
            get_board_fn=lambda: list(last_written),
            apply_move_fn=lambda _: None,
        )
        self.assertFalse(clear)
        self.assertEqual(exp[30], "Metal_3")


if __name__ == "__main__":
    unittest.main()
