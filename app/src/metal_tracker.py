"""Pure metal block countdown reconciliation logic for Shuffle-Move-Helper.

This module uses only the Python standard library so it can be imported and
unit-tested without ADB, OpenCV, MediaPipe, or Tkinter.
"""

from typing import Callable, Optional

METAL_COUNTERS: dict[str, int] = {
    "Metal": 5,
    "Metal_5": 5,
    "Metal_4": 4,
    "Metal_3": 3,
    "Metal_2": 2,
    "Metal_1": 1,
}

BARRIER_PREFIX = "Barrier_"
BOARD_SIZE = 36
NUM_ROWS = 6
NUM_COLS = 6


def strip_barrier_prefix(name: str) -> tuple[bool, str]:
    if name.startswith(BARRIER_PREFIX):
        return True, name[len(BARRIER_PREFIX):]
    return False, name


def is_metal_name(name: str) -> bool:
    _, base = strip_barrier_prefix(name)
    return base in METAL_COUNTERS


def metal_counter(name: str) -> Optional[int]:
    _, base = strip_barrier_prefix(name)
    return METAL_COUNTERS.get(base)


def format_metal_name(counter: int, is_barrier: bool = False) -> str:
    if counter >= 5:
        base = "Metal"
    elif counter >= 1:
        base = f"Metal_{counter}"
    else:
        base = "Air"
    return f"{BARRIER_PREFIX}{base}" if is_barrier else base


def parse_board_response(response: str) -> Optional[list[str]]:
    if not response or not isinstance(response, str):
        return None
    text = response.strip()
    if text.startswith("OK "):
        text = text[3:].strip()
    if not text.startswith("BOARD "):
        return None
    payload = text[6:].strip()
    if "|" not in payload:
        return None
    species_csv, _frozen_csv = payload.split("|", 1)
    species = [s.strip() for s in species_csv.split(",")]
    if len(species) != BOARD_SIZE:
        return None
    return species


def decrement_metal_board(board_names: list[str], steps: int = 1) -> list[str]:
    if steps <= 0:
        return list(board_names)
    updated: list[str] = []
    for name in board_names:
        is_barr, _ = strip_barrier_prefix(name)
        cnt = metal_counter(name)
        if cnt is None:
            updated.append(name)
        else:
            new_cnt = cnt - steps
            if new_cnt <= 0:
                updated.append("Air")
            else:
                updated.append(format_metal_name(new_cnt, is_barrier=is_barr))
    return updated


def did_move_execute(
    pre_moves: Optional[int],
    curr_moves: Optional[int],
    pre_board: Optional[list[str]],
    curr_board: list[str],
) -> bool:
    if (
        pre_moves is not None
        and curr_moves is not None
        and pre_moves >= 0
        and curr_moves >= 0
    ):
        return curr_moves < pre_moves
    if (
        pre_board is not None
        and len(pre_board) == BOARD_SIZE
        and len(curr_board) == BOARD_SIZE
    ):
        diffs = sum(1 for a, b in zip(pre_board, curr_board) if a != b)
        return diffs >= 3
    return False


def detect_manual_metal_edits(
    last_written_board: Optional[list[str]],
    live_board: Optional[list[str]],
) -> dict[int, int]:
    if (
        last_written_board is None
        or live_board is None
        or len(last_written_board) != BOARD_SIZE
        or len(live_board) != BOARD_SIZE
    ):
        return {}
    edits: dict[int, int] = {}
    for idx in range(BOARD_SIZE):
        old_cnt = metal_counter(last_written_board[idx])
        new_cnt = metal_counter(live_board[idx])
        if new_cnt is not None and new_cnt != old_cnt:
            edits[idx] = new_cnt
    return edits


def boards_differ(
    board_a: Optional[list[str]],
    board_b: Optional[list[str]],
) -> bool:
    if board_a is None or board_b is None:
        return True
    if len(board_a) != BOARD_SIZE or len(board_b) != BOARD_SIZE:
        return True
    for a, b in zip(board_a, board_b):
        _, base_a = strip_barrier_prefix(a)
        _, base_b = strip_barrier_prefix(b)
        if base_a != base_b:
            return True
    return False


def reconcile_metal_board(
    scanned_names: list[str],
    expected_board: Optional[list[str]],
    tapper_degraded: bool = False,
) -> list[str]:
    if (
        expected_board is None
        or len(scanned_names) != BOARD_SIZE
        or len(expected_board) != BOARD_SIZE
    ):
        return list(scanned_names)

    result = list(scanned_names)
    for col in range(NUM_COLS):
        # Collect bottom-to-top (descending row indices)
        scan_rows = [
            r for r in range(NUM_ROWS - 1, -1, -1)
            if is_metal_name(scanned_names[r * NUM_COLS + col])
        ]
        exp_items = [
            (r, metal_counter(expected_board[r * NUM_COLS + col]))
            for r in range(NUM_ROWS - 1, -1, -1)
            if is_metal_name(expected_board[r * NUM_COLS + col])
        ]
        if not scan_rows or not exp_items:
            continue
        if tapper_degraded and len(scan_rows) != len(exp_items):
            continue

        e_len = len(exp_items)
        s_len = len(scan_rows)
        # DP maximizing (matched_count, -total_fall_distance)
        # Both lists are bottom-to-top so matching (e, s) requires scan_rows[s] >= exp_items[e][0].
        dp: list[list[tuple[int, int]]] = [
            [(0, 0)] * (s_len + 1) for _ in range(e_len + 1)
        ]
        choice: list[list[str]] = [
            ["skip_e"] * (s_len + 1) for _ in range(e_len + 1)
        ]

        for e_idx in range(1, e_len + 1):
            r_exp, _ = exp_items[e_idx - 1]
            for s_idx in range(1, s_len + 1):
                r_scan = scan_rows[s_idx - 1]

                best = dp[e_idx - 1][s_idx]
                act = "skip_e"

                cand_skip_s = dp[e_idx][s_idx - 1]
                if cand_skip_s > best:
                    best = cand_skip_s
                    act = "skip_s"

                if r_scan >= r_exp:
                    fall_dist = r_scan - r_exp
                    prev_m, prev_neg_d = dp[e_idx - 1][s_idx - 1]
                    cand_match = (prev_m + 1, prev_neg_d - fall_dist)
                    if cand_match > best:
                        best = cand_match
                        act = "match"

                dp[e_idx][s_idx] = best
                choice[e_idx][s_idx] = act

        # Backtrack to assign counters to matched scanned metal blocks
        e_idx, s_idx = e_len, s_len
        while e_idx > 0 and s_idx > 0:
            act = choice[e_idx][s_idx]
            if act == "match":
                r_scan = scan_rows[s_idx - 1]
                _, k_exp = exp_items[e_idx - 1]
                idx = r_scan * NUM_COLS + col
                is_barr, _ = strip_barrier_prefix(scanned_names[idx])
                if k_exp is not None:
                    result[idx] = format_metal_name(k_exp, is_barrier=is_barr)
                e_idx -= 1
                s_idx -= 1
            elif act == "skip_s":
                s_idx -= 1
            else:
                e_idx -= 1

    return result


def _has_decremented_metal(board: list[str]) -> bool:
    return any(metal_counter(cell) in (1, 2, 3, 4) for cell in board)


def _boards_share_stage(live_board: list[str], scanned_names: list[str]) -> bool:
    if "Air" in live_board:
        return True
    live_species = {
        strip_barrier_prefix(c)[1]
        for c in live_board
        if not is_metal_name(c) and strip_barrier_prefix(c)[1] != "Air"
    }
    scan_species = {
        strip_barrier_prefix(c)[1]
        for c in scanned_names
        if not is_metal_name(c) and strip_barrier_prefix(c)[1] != "Air"
    }
    overlap = len(live_species & scan_species)
    needed = min(2, len(live_species), len(scan_species))
    return overlap >= needed if needed > 0 else True


def resolve_expected_board(
    scanned_names: list[str],
    moves_left_int: int,
    pending_move: Optional[str],
    pre_move_moves_left: Optional[int],
    pre_move_board: Optional[list[str]],
    last_written_board: Optional[list[str]],
    last_scan_moves_left: Optional[int],
    get_board_fn: Callable[[], Optional[list[str]]],
    apply_move_fn: Callable[[str], Optional[list[str]]],
) -> tuple[Optional[list[str]], bool]:
    """Advance Shuffle-Move on confirmed moves and return (expected_board, clear_pending)."""
    if (
        last_scan_moves_left is not None
        and moves_left_int >= 0
        and moves_left_int > last_scan_moves_left
    ):
        return None, True

    if pending_move:
        moved = did_move_execute(
            pre_move_moves_left,
            moves_left_int,
            pre_move_board,
            scanned_names,
        )
        if moved:
            pre_apply_board = get_board_fn()
            post_move_board = apply_move_fn(pending_move)
            if post_move_board is not None:
                if pre_apply_board is not None and last_written_board is not None:
                    edits = detect_manual_metal_edits(last_written_board, pre_apply_board)
                    if edits:
                        adjusted = list(post_move_board)
                        for idx, edited_cnt in edits.items():
                            if is_metal_name(adjusted[idx]):
                                is_barr, _ = strip_barrier_prefix(adjusted[idx])
                                new_cnt = edited_cnt - 1
                                adjusted[idx] = (
                                    "Air"
                                    if new_cnt <= 0
                                    else format_metal_name(new_cnt, is_barrier=is_barr)
                                )
                        post_move_board = adjusted
                return post_move_board, True

            if pre_apply_board is not None:
                if (
                    last_written_board is not None
                    and boards_differ(pre_apply_board, last_written_board)
                    and "Air" in pre_apply_board
                ):
                    return pre_apply_board, True
                return decrement_metal_board(pre_apply_board, 1), True
            if last_written_board is not None:
                return decrement_metal_board(last_written_board, 1), True
            return None, True

        live_board = get_board_fn() if last_written_board is not None else None
        return live_board, True

    if last_written_board is None:
        live_board = get_board_fn()
        if (
            live_board is not None
            and _has_decremented_metal(live_board)
            and _boards_share_stage(live_board, scanned_names)
        ):
            return live_board, False
        return None, False

    live_board = get_board_fn()
    if live_board is None:
        return None, False

    if (
        last_scan_moves_left is not None
        and moves_left_int >= 0
        and moves_left_int < last_scan_moves_left
    ):
        if not boards_differ(live_board, last_written_board):
            return decrement_metal_board(live_board, last_scan_moves_left - moves_left_int), False
        return live_board, False

    if last_scan_moves_left is None or moves_left_int < 0:
        if not boards_differ(live_board, last_written_board) and did_move_execute(
            None, None, last_written_board, scanned_names
        ):
            return decrement_metal_board(live_board, 1), False

    return live_board, False
