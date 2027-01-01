from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional
import cv2
import numpy as np
from pathlib import Path
from src.embed import loaded_embedder
from src import constants, custom_utils, config_utils, socket_utils, shuffle_config_files, adb_utils, log_utils, file_utils, tapper_utils, metal_tracker, board_settle, audio_capture
from src.board_settle import BoardSettleTracker, SettleDecision
from src.execution_variables import current_run
from src.classes import Icon, Match, Pokemon, MatchResult, Board
from src.puzzle_solver import move_data
import statistics
import time
import os
import shutil
from datetime import datetime
import traceback
import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from main import ImageSelectorApp

log = log_utils.get_logger()

loaded_icons_cache: dict[str, Icon] = {}
_icon_matrix_cache: dict = {}
_worker_pool = ThreadPoolExecutor(max_workers=3)
_audio_monitor: Optional[audio_capture.ScrcpyAudioMonitor] = None
fixed_tuple_positions = [("None", 7), ("None", 10)]


def ensure_audio_monitor_started() -> Optional[audio_capture.ScrcpyAudioMonitor]:
    global _audio_monitor
    if _audio_monitor is not None and _audio_monitor.is_running:
        return _audio_monitor
    if _audio_monitor is None:
        _audio_monitor = audio_capture.ScrcpyAudioMonitor(
            lambda: current_run.adb_device,
            logger=log,
        )
    if _audio_monitor.start():
        return _audio_monitor
    return None


def stop_audio_monitor() -> None:
    global _audio_monitor
    if _audio_monitor is not None:
        _audio_monitor.stop()
        _audio_monitor = None

def load_icon_classes(values_to_execute: list[Pokemon], has_barriers):
    icons_list = []
    if not loaded_icons_cache:
        _icon_matrix_cache.clear()
        log.debug("Icons Cache is Empty, starting a new one")
    for pokemon in values_to_execute:
        if pokemon.disabled:
            continue
        if pokemon.name in loaded_icons_cache:
            icons_list.append(loaded_icons_cache.get(pokemon.name))
        else:
            new_icon = Icon(pokemon.name, pokemon.path, False, pokemon.stage_added)
            icons_list.append(new_icon)
            loaded_icons_cache[new_icon.name] = new_icon
        if has_barriers and not custom_utils.is_fake_barrier_active():
            pokemon_barrier_name = f"{constants.BARRIER_PREFIX}{pokemon.name}"
            if pokemon_barrier_name in loaded_icons_cache:
                icons_list.append(loaded_icons_cache.get(pokemon_barrier_name))
            else:
                new_icon = Icon(pokemon.name, pokemon.path, True, pokemon.stage_added)
                icons_list.append(new_icon)
                loaded_icons_cache[new_icon.name] = new_icon
    if custom_utils.is_survival_mode() and len(current_run.fake_matches) == 0:
        for pokemon in values_to_execute:
            if pokemon.stage_added:
                icon = Icon(pokemon.name, pokemon.path, False, True)
                match = Match(None, None, icon)
                current_run.fake_matches.append(match)
                if len(current_run.fake_matches) > 20:
                    break
    return icons_list


def change_filename_in_path(original_path, new_filename="", suffix="", prefix=""):
    if isinstance(original_path, str):
        custom_path = Path(original_path)
    elif isinstance(original_path, Path):
        custom_path = original_path
    else:
        raise Exception("Incorrect Path")
    filename_without_extension = custom_path.stem
    if new_filename:
        return custom_path.with_name(f"{new_filename}{custom_path.suffix}")
    else:
        if suffix:
            return  custom_path.with_name(f"{filename_without_extension}{suffix}{custom_path.suffix}")
        if prefix:
            return custom_path.with_name(f"{prefix}{filename_without_extension}{custom_path.suffix}")
    

def cut_borders(image, border_size=5):
    # Get image dimensions
    height, width = image.shape[:2]

    # Specify the region to keep (excluding the border)
    top = border_size
    bottom = height - border_size
    left = border_size
    right = width - border_size

    # Crop the image
    cropped_image = image[top:bottom, left:right]

    return cropped_image


def _get_icon_matrix(icons_list: List[Icon]):
    cache_key = tuple((id(icon), len(icon.images_list)) for icon in icons_list)
    cached = _icon_matrix_cache.get(cache_key)
    if cached is not None:
        return cached
    vecs = []
    meta = []
    for icon in icons_list:
        for icon_image in icon.images_list:
            vec = getattr(icon_image, "embed_vec", None)
            if vec is None:
                raw_vec = np.asarray(icon_image.embed.embedding, dtype=np.float32)
                norm = float(np.linalg.norm(raw_vec))
                vec = (raw_vec / norm) if norm > 0.0 else raw_vec
            vecs.append(vec)
            meta.append((icon.name, icon_image.image))
    if not vecs:
        result = (None, [])
    else:
        icon_mat = np.stack(vecs, axis=0).astype(np.float32, copy=False)
        result = (icon_mat, meta)
    # Keep cache small when teams change frequently
    if len(_icon_matrix_cache) > 8:
        _icon_matrix_cache.clear()
    _icon_matrix_cache[cache_key] = result
    return result


def _apply_fake_barrier_if_needed(best_match: Match, original_image, has_barriers):
    if has_barriers and custom_utils.is_fake_barrier_active():
        fake_barrier_img = custom_utils.resize_cv2_image(cut_borders(original_image), constants.downscale_res)
        if fake_barrier_img is not None and has_white_border(fake_barrier_img):
            best_match.name = f"{constants.BARRIER_PREFIX}{best_match.name}" #type: ignore
            best_match.match_icon = custom_utils.add_transparent_image(best_match.match_icon) #type: ignore
    return best_match


def _normalize_embedding_matrix(embeddings) -> np.ndarray:
    mat = np.stack([np.asarray(e.embedding, dtype=np.float32) for e in embeddings], axis=0)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms = np.where(norms > 0.0, norms, 1.0)
    return mat / norms


def match_cells_vectorized(cell_list, icons_list: List[Icon], has_barriers) -> List[Match]:
    target_h, target_w = constants.downscale_res[1], constants.downscale_res[0]
    resized_cells = [
        cell if (cell.shape[0] == target_h and cell.shape[1] == target_w)
        else cv2.resize(cell, constants.downscale_res)
        for cell in cell_list
    ]
    icon_mat, meta = _get_icon_matrix(icons_list)
    if icon_mat is None or not resized_cells:
        return [compare_with_list(cell, icons_list, has_barriers) for cell in resized_cells]

    cell_embeds = [loaded_embedder.create_embed_from_np(cell) for cell in resized_cells]
    cell_mat = _normalize_embedding_matrix(cell_embeds)
    sims = cell_mat @ icon_mat.T
    best_indices = np.argmax(sims, axis=1)

    matches: List[Match] = []
    for i, cell in enumerate(resized_cells):
        best_idx = int(best_indices[i])
        name, match_img = meta[best_idx]
        match = Match.from_precomputed(cell, name, float(sims[i, best_idx]), match_img)
        _apply_fake_barrier_if_needed(match, cell, has_barriers)
        matches.append(match)
    return matches


def compare_with_list(original_image, icons_list: List[Icon], has_barriers):
    embed = loaded_embedder.create_embed_from_np(original_image)
    icon_mat, meta = _get_icon_matrix(icons_list)
    if icon_mat is not None:
        raw_vec = np.asarray(embed.embedding, dtype=np.float32)
        norm = float(np.linalg.norm(raw_vec))
        vec = (raw_vec / norm) if norm > 0.0 else raw_vec
        sims = icon_mat @ vec
        best_idx = int(np.argmax(sims))
        name, match_img = meta[best_idx]
        best_match = Match.from_precomputed(original_image, name, float(sims[best_idx]), match_img)
        return _apply_fake_barrier_if_needed(best_match, original_image, has_barriers)

    best_match = None
    for icon in icons_list:
        match = Match(original_image, embed, icon)
        if not best_match or best_match.cosine_similarity < match.cosine_similarity:
            best_match = match
    if best_match is not None:
        _apply_fake_barrier_if_needed(best_match, original_image, has_barriers)
    return best_match

def has_white_border(image, threshold=170, border_size=10, debug=False):
    # height, width = image.shape[:2]
    if debug:
        top_border_img = image[:border_size, :]
        bottom_border_img = image[-border_size:, :]
        left_border_img = image[:, :border_size]
        right_border_img = image[:, -border_size:]

        top_border_mean = np.mean(top_border_img)
        bottom_border_mean = np.mean(bottom_border_img)
        left_border_mean = np.mean(left_border_img)
        right_border_mean = np.mean(right_border_img)
        
        log.debug(top_border_mean, bottom_border_mean, left_border_mean, right_border_mean)
        
        file_utils.show_cv2_as_pil(top_border_img)
        file_utils.show_cv2_as_pil(bottom_border_img)
        file_utils.show_cv2_as_pil(left_border_img)
        file_utils.show_cv2_as_pil(right_border_img)

    top_border = np.mean(image[:border_size, :])  > threshold
    bottom_border = np.mean(image[-border_size:, :]) > threshold
    left_border = np.mean(image[:, :border_size]) > threshold
    right_border = np.mean(image[:, -border_size:]) > threshold

    return [top_border, bottom_border, left_border, right_border].count(True) >= 3 


def calculate_percentage_difference(num1, num2):
    average = (num1 + num2) / 2
    percentage_difference = abs((num1 - num2) / average) * 100
    return percentage_difference

def predict(original_image, icons_list, has_barriers) -> Match:
    resized = cv2.resize(original_image, constants.downscale_res)
    return compare_with_list(resized, icons_list, has_barriers)

def make_cell_list(forced_board_image=None, cell_size=None):
    if forced_board_image is None:
        img = custom_utils.capture_board_screensot()
        return custom_utils.make_cell_list_from_img(img, cell_size=cell_size)
    else:
        return custom_utils.make_cell_list_from_img(forced_board_image, cell_size=cell_size)

def get_metrics(match_list):
    numbers_list = [match.cosine_similarity for match in match_list]
    return {
    "maximum": max(numbers_list),
    "minimum": min(numbers_list),
    "median": statistics.median(numbers_list),
    "variance": statistics.variance(numbers_list),
    }

def handle_skip_shuffle_move(icons_list, forced_board_image, has_barriers, source):
    return MatchResult(match_list=match_cell_with_icons(icons_list, make_cell_list(forced_board_image), has_barriers, source, True))

def verify_or_enter_stage(current_screen_image, source, pre_checked_on_stage=None):
    if is_on_stage(current_screen_image, source, pre_checked_on_stage=pre_checked_on_stage):
        if pre_checked_on_stage is None:
            current_run.is_combo_active = verify_active_combo(current_screen_image, source)
        else:
            current_run.is_combo_active = False
        if not current_run.survival_mode_current_running and custom_utils.is_survival_mode():
            current_run.survival_mode_current_running = True
            current_run.survival_mode_current_id = datetime.now()
            current_run.survival_mode_current_running_path = Path(constants.DEBUG_SURVIVAL_IMAGE_FOLDER, current_run.survival_mode_current_id.strftime('%Y_%m_%d_%H_%M'))
    else:
        if should_auto_next_stage():
            click_buttons_to_enter_new_stage(current_screen_image, source)
        else:
            current_run.auto_disabled_count+= 1
            log.debug("Stage isn't active and next stage is disabled")
            if current_run.auto_disabled_count > 2:
                log.debug("Disabling Loop because auto next stage is disabled")
                current_run.disable_loop = True
        return MatchResult()
    return None

def initialize_run_flags():
    current_run.mega_activated_this_round = False
    current_run.last_execution_swiped = False

def verify_and_execute_tapper(source, current_board: Board):
    if custom_utils.is_tapper_active() and custom_utils.safe_convert_to_int(current_board.moves_left, 0) > 0:
        executed_tapper = execute_tapper(current_board, source)
        return executed_tapper
    return False

def get_stage_parameters(current_screen_image):
    is_timed = custom_utils.is_timed_stage()
    is_meowth = (not is_timed) and custom_utils.is_meowth_stage()
    need_stage_name = (not is_timed) and (custom_utils.is_survival_mode() or current_run.current_stage == constants.RANDOM)
    is_esc = (not is_timed) and custom_utils.adb_utils.is_escalation_battle()

    stage_cached = (
        current_run.id is not None
        and current_run.cached_stage_name_id == current_run.id
    )
    need_stage_name_ocr = (need_stage_name or is_esc) and not (stage_cached and current_run.stage_name)
    need_esc_num_ocr = is_esc and not (stage_cached and current_run.escalation_stage_number)
    need_score_ocr = is_meowth or is_esc

    futures = {}
    futures["moves"] = _worker_pool.submit(adb_utils.get_moves_left, current_screen_image, True)
    if not is_timed:
        futures["countdown"] = _worker_pool.submit(adb_utils.get_disruption_countdown, current_screen_image, True)
    if need_score_ocr:
        futures["score"] = _worker_pool.submit(adb_utils.get_current_score, current_screen_image, True)
    if need_stage_name_ocr:
        futures["stage_name"] = _worker_pool.submit(adb_utils.get_current_stage_name, current_screen_image)
    if need_esc_num_ocr:
        futures["esc_num"] = _worker_pool.submit(adb_utils.get_current_stage_number, current_screen_image)

    moves_left = futures["moves"].result()
    current_run.disruption_countdown = futures["countdown"].result() if "countdown" in futures else None
    log.debug(f"Disruption countdown: {current_run.disruption_countdown}")
    current_score = futures["score"].result() if "score" in futures else ""

    if "stage_name" in futures:
        current_stage_name = futures["stage_name"].result()
        current_run.stage_name = current_stage_name
        if current_stage_name:
            current_run.stage_shuflle_move_id = shuffle_config_files.get_stage_shuffle_move_id(current_stage_name)
    elif (need_stage_name or is_esc) and current_run.stage_name:
        current_stage_name = current_run.stage_name
    else:
        current_stage_name = ""

    if "esc_num" in futures:
        current_run.escalation_stage_number = futures["esc_num"].result()

    if (need_stage_name_ocr or need_esc_num_ocr) and current_run.id is not None:
        if current_run.stage_name and (not is_esc or current_run.escalation_stage_number):
            current_run.cached_stage_name_id = current_run.id

    current_run.remaining_moves = moves_left
    current_run.stage_score = current_score
    return moves_left, current_score, current_stage_name

# def update_board_with_stage_parameters(current_screen_image, current_board):
#     current_board.moves_left = adb_utils.get_moves_left(current_screen_image)
#     log.debug(f"Stage Moves Left: {current_board.moves_left}")
#     if not custom_utils.is_timed_stage():
#         if custom_utils.is_meowth_stage():
#             current_board.current_score = adb_utils.get_current_score(current_screen_image)
#         if custom_utils.is_survival_mode() or current_run.current_stage == "RANDOM":
#             current_board.stage_name = adb_utils.get_current_stage_name(current_screen_image)

def save_debug_objects(result="", match_list=[], is_manual=False):
    try:
        if is_manual:
            session_folder = Path(constants.DEBUG_STAGES_IMAGE_FOLDER, "manual")
            os.makedirs(session_folder, exist_ok=True)
            current_move = custom_utils.get_next_filename_number_on_start(session_folder, "match_image.png")[0:2]
        elif not current_run.id:
            return
        elif custom_utils.is_escalation_battle():
            folder_name = f"{current_run.stage_name}_{current_run.escalation_stage_number}_{current_run.id.strftime('%Y_%m_%d_%H_%M')}"
            session_folder = Path(constants.DEBUG_STAGES_IMAGE_FOLDER, folder_name)
            current_run.move_number+= 1
            current_move = f"{current_run.move_number:02d}"
        else:
            session_folder = Path(constants.DEBUG_STAGES_IMAGE_FOLDER, current_run.id.strftime('%Y_%m_%d_%H_%M'))
            current_run.move_number+= 1
            current_move = f"{current_run.move_number:02d}"
        id_folder = Path(session_folder, "configs", f"{current_move}")
        match_folder = Path(session_folder, "matches")
        boards_folder = Path(id_folder, "boards")
        os.makedirs(session_folder, exist_ok=True)
        os.makedirs(id_folder, exist_ok=True)
        os.makedirs(match_folder, exist_ok=True)
        os.makedirs(boards_folder, exist_ok=True)

        match_image = custom_utils.make_match_image_comparison(result, match_list)
        screen_src = current_run.last_screen_image if current_run.last_screen_image is not None else cv2.imread(constants.LAST_SCREEN_IMAGE_PATH)
        screen_image = custom_utils.add_result_to_screen(result, screen_src)

        custom_utils.compress_image_and_save(match_image, Path(match_folder, f"match_{current_move}.jpeg").as_posix())
        custom_utils.compress_image_and_save(screen_image, Path(session_folder, f"screen_{current_move}.jpeg").as_posix())
        shutil.copy(shuffle_config_files.PREFERENCES_PATH, id_folder)
        shutil.copy(shuffle_config_files.GRADING_MODES_PATH, id_folder)
        shutil.copy(shuffle_config_files.BOARD_PATH, boards_folder)
    except Exception as ex:
        log.error(f"Error on save_debug_objects: {ex}")
        return

def is_swipe_enabled(source, board_settled=False):
    if source == "manual":
        return True
    if custom_utils.is_fast_swipe() or custom_utils.is_timed_stage():
        return True
    if current_run.is_combo_active:
        return False
    if board_settled:
        return True
    if not current_run.last_swipe_timer:
        return True
    last_swipe_time = custom_utils.time_difference_in_seconds(current_run.last_swipe_timer)
    if last_swipe_time > 2:
        return True
    return False

def verify_active_combo(current_screen_image, source):
    return adb_utils.has_icon_match(current_screen_image, constants.COMBO_IMAGE, source, "Combo", extra_timeout=0, click=False, min_point=15)

def execute_tapper(current_board: Board, source):
    if current_board.has_mega:
        mega_position_list = get_mega_match_active(current_board)
        if len(mega_position_list) == 0:
            return False
        interest_list = ["Barrier", "Metal", "Fog", "Stage_Added"]
        final_sequence = [process_tap_match(match, current_board.extra_supports_list) for match in current_board.match_sequence]
        for idx in mega_position_list:
            final_sequence[idx] = "Air"
        tapper_dict = custom_utils.split_list_to_dict(final_sequence, interest_list)
        tapper_dict["Barrier"] = [idx for idx, value in enumerate(current_board.barrier_list) if value == 'true' and final_sequence[idx] != "None"]
        list_of_tuples = [(key, value) for key in interest_list for value in tapper_dict[key]]

        if current_board.mega_name in ["Charizard_sx", "Pinsir", "Camerupt", "Rayquaza_s"]:
            shape="cross"
            num_points=2
        elif current_board.mega_name in ["Tyranitar", "Aggron"]:
            shape="cross"
            num_points=3
        elif current_board.mega_name in ["Beedrill"]:
            shape="square"
            num_points=1
        else:
            shape="cross"
            num_points=2
        logic = ""
        results_idx = []
        if len(tapper_dict["Barrier"]) > 0 or len(list_of_tuples) > 2:
            results_idx = tapper_utils.find_taps_to_clear_more_disruptions(final_sequence, shape, num_points)
            logic = "clear more disruptions"
        else:
            results_idx = tapper_utils.find_taps_to_make_extra_matches(final_sequence, shape, num_points)
            logic = "make extra matches"
            if len(results_idx) == 0:
                results_idx = tapper_utils.find_taps_to_clear_more_disruptions(final_sequence, shape, num_points)
                logic = "clear more disruptions because no good play was found"
        for index in results_idx:
            if custom_utils.is_adb_move_enabled() and not source == "manual":
                x, y = adb_utils.click_on_board_index(index, source)
                x, y = adb_utils.click_on_board_index(index, source)
                x, y = adb_utils.click_on_board_index(index, source)
                log.debug(f"Tapping at cell {index+1} - {x}, {y} with the {logic} logic")             
        return True

def get_mega_match_active(current_board: Board):
    if current_board.has_mega:
        return custom_utils.find_matches_of_3(current_board.match_sequence, current_board.mega_name, also_mega=True)

def process_tap_match(match: Match, stage_added_list: list[str]):
    if match.cosine_similarity < 0.3:
        return "None"
    if any([True if (stage_added_name in match.name) else False for stage_added_name in stage_added_list]):
        if "Barrier" in match.name:
            return "Barrier_Stage_Added"
        else:
            return "Stage_Added"
    return match.name

def click_buttons_to_enter_new_stage(current_screen_image, source):
    log.debug("Starting Click Buttons Check")
    current_run.non_stage_count+= 1
    if adb_utils.is_escalation_battle():
        adb_utils.verify_angry_mode(current_screen_image, source)
    adb_utils.check_hearts(current_screen_image, source)
    if current_run.disable_loop or current_run.awakened_from_sleep: #Cancel Current loop run.
        return
    adb_utils.check_buttons_to_click(current_screen_image, source)
    # log.debug("Finished Click Buttons Check")

def match_cell_with_icons(icons_list, cell_list, has_barriers, source, combo_is_running=False, current_stage_name="", apply_survival_logic=True) -> List[Match]:
    timed_stage = custom_utils.is_timed_stage()
    match_list: List[Match] = match_cells_vectorized(cell_list, icons_list, has_barriers)
    if not timed_stage and not combo_is_running and not current_run.last_execution_swiped:
        for idx, result in enumerate(match_list):
            if result.name in ["Fog", "_Fog"]:
                match_list[idx] = update_fog_match(result, icons_list, has_barriers, idx, source)
    if timed_stage:
        mask_already_existant_matches(match_list, icons_list)
    if current_run.bad_board_count > 10:
        mask_already_existant_matches(match_list, icons_list)
    if current_run.survival_mode_current_stage_loop_count > 200:
        mask_already_existant_matches(match_list, icons_list)
    if apply_survival_logic and source == "loop" and custom_utils.is_survival_mode():
        survival_mode_custom_logics1(match_list, icons_list, current_stage_name)
    return match_list

def mask_already_existant_matches(match_list: List[Match], icons_list) -> List[Match]:
    if len(current_run.fake_matches) == 0 and custom_utils.is_survival_mode():
        for pokemon_icon in icons_list:
            if pokemon_icon.stage_added and not any([match.name == pokemon_icon.name for match in current_run.fake_matches]):
                match = Match(None, None, pokemon_icon)
                current_run.fake_matches.append(match)
                if len(current_run.fake_matches) > 20:
                    break
    elif len(current_run.fake_matches) == 0:
        current_run.load_fake_matchs([icon.name for icon in icons_list])
    match_list = custom_utils.replace_all_3_matches_indices_and_air(match_list, current_run.metal_match, current_run)
    return match_list

def is_on_stage(original_image, source, pre_checked_on_stage=None):
    if pre_checked_on_stage is not None:
        on_stage = pre_checked_on_stage
    else:
        on_stage = adb_utils.has_icon_match(original_image, constants.ACTIVE_BOARD_IMAGE, source, "StageMenu", extra_timeout=0, click=False, min_point=8)
    if on_stage:
        current_run.non_stage_count = 0
        current_run.first_move = False
        if not current_run.id:
            current_run.id = datetime.now()
            if custom_utils.is_survival_mode():
                time.sleep(4)
                original_image = adb_utils.get_new_screenshot()
                current_run.survival_mode_current_stage+= 1
                read_stage_name = adb_utils.get_current_stage_name(original_image)
                real_stage_name = shuffle_config_files.get_stage_shuffle_move_id(read_stage_name, True)
                if real_stage_name == "NONE":
                    time.sleep(4)
                    original_image = adb_utils.get_new_screenshot()
                    read_stage_name = adb_utils.get_current_stage_name(original_image)
                    real_stage_name = shuffle_config_files.get_stage_shuffle_move_id(read_stage_name, True)
                moves = adb_utils.get_moves_left(original_image)
                stage_text = adb_utils.get_current_stage_number(original_image)
                current_run.survival_mode_current_stage_name = real_stage_name
                custom_utils.started_stage(current_run.survival_mode_current_stage, stage_text, real_stage_name, moves)
                stage_text = f"{stage_text} - {real_stage_name} - {moves} moves"
                first_move_survival_test(real_stage_name)
            elif custom_utils.is_stage_pause():
                time.sleep(2)
                original_image = adb_utils.get_new_screenshot()
                stage_text = adb_utils.get_current_stage_number(original_image)
            elif custom_utils.is_escalation_battle():
                time.sleep(4)
                stage_text = adb_utils.get_current_stage_number(original_image)
            else:
                stage_text = adb_utils.get_current_stage_number(original_image)
            if not custom_utils.is_survival_mode():
                custom_utils.send_telegram_message(f"Stage - {stage_text}")
            current_run.first_move = True
            current_run.stage_timer = time.time()
            current_run.move_number = 0
            if current_run.last_stage_had_anger:
                log.warning("Last Stage Had Anger Active, forcing clear the angry mode")
                current_run.last_stage_had_anger = False
                current_run.angry_mode_active = False
            if current_run.angry_mode_active:
                log.warning("Starting a stage with angry mode, setting the last_stage_variable to test")
                current_run.angry_mode_active = False
                current_run.last_stage_had_anger = True
    if not on_stage:
        if current_run.id is not None:
            if custom_utils.is_debug_mode_active():
                save_debug_objects()
            stage_text = adb_utils.get_end_stage_score(original_image)
            if custom_utils.is_survival_mode():
                time.sleep(1)
                original_image = adb_utils.get_new_screenshot()
                custom_utils.ended_the_stage()
                if "---" in adb_utils.get_end_stage_score(original_image):
                    custom_utils.send_telegram_message(f"Lost Survival Mode at stage {current_run.survival_mode_current_stage}")
                    custom_utils.ended_the_stage(False)
                    current_run.clear_survival_variables()
                elif current_run.survival_mode_current_stage == 60:
                    custom_utils.ended_the_stage(True)
                    custom_utils.send_telegram_message(f"Won Survival Mode")
                    current_run.clear_survival_variables()
            else:
                if custom_utils.is_stage_pause():
                    time.sleep(2)
                    original_image = adb_utils.get_new_screenshot()
                    stage_text = adb_utils.get_end_stage_score(original_image)
                if current_run.has_drops:
                    stage_text = f" DROPS and {stage_text}"
                if custom_utils.custom_utils.is_meowth_stage():
                    stage_text = f" {adb_utils.get_end_stage_coins(original_image)} COINS and {stage_text}"
                custom_utils.send_telegram_message(f"Ended Stage With {stage_text}")
            current_run.clear_stage_variables()
    elif on_stage and not current_run.stage_timer:
        current_run.stage_timer = time.time()
    elif on_stage and custom_utils.time_difference_in_seconds(current_run.stage_timer) > 60:
        adb_utils.has_text_match(original_image, "NoOutOfTime", source, custom_search_text="No")
        adb_utils.has_text_match(original_image, "Retry", source)
        current_run.stage_timer = None
    return on_stage

def should_auto_next_stage():
    return config_utils.config_values.get("auto_next_stage")

def update_fog_match(result, icons_list, has_barriers, idx, source):
    new_img = adb_utils.update_fog_image(idx, source)
    new_result = predict(new_img, icons_list, has_barriers)
    if new_result.name == "Fog":
        return predict(new_img, [current_run.metal_icon], False)
    return new_result

# def start_from_bot(pokemon_list: list[Pokemon], has_barriers, image, current_stage, source="bot", create_image=False):
#     icons_list = load_icon_classes(pokemon_list, has_barriers)
#     match_list: List[Match] = []
#     cell_list = custom_utils.make_cell_list_from_img(image)
#     for cell in cell_list:
#         result = predict(cell, icons_list, has_barriers)
#         match_list.append(result)
#     current_board = Board(match_list, pokemon_list, icons_list)
#     shuffle_config_files.update_shuffle_move_files(current_board, source, current_stage)
#     result = socket_utils.loadNewBoard()
#     result_image = None
#     if create_image:
#         result_image = custom_utils.make_match_image_comparison(result, match_list)
#     return MatchResult(result=result, match_image=result_image, match_list=match_list)

def try_mid_combo_tapper(current_screen_image, icons_list, pokemon_list: list[Pokemon], has_barriers, source) -> bool:
    """Lightweight tapper-only check during active combo (no OCR, no disk writes, no solver)."""
    board_crop = adb_utils.crop_board(current_screen_image)
    cell_list = make_cell_list(board_crop, cell_size=constants.downscale_res[0])
    match_list = match_cell_with_icons(
        icons_list,
        cell_list,
        has_barriers,
        source,
        combo_is_running=True,
        apply_survival_logic=False,
    )
    current_board = Board(
        match_list,
        pokemon_list,
        icons_list,
        current_run.fake_matches,
        current_run.remaining_moves or "5",
        current_run.stage_score,
        current_run.stage_name,
    )
    _, barrier_list, mega_name = shuffle_config_files.process_pokemon_names_list(current_board.sequence_names_list)
    _, _, forced_mega_name = shuffle_config_files.process_pokemon_names_list(current_board.original_complete_names_list)
    mega_candidates = {
        name.split(constants.MEGA_PREFIX, 1)[1]
        for name in current_board.original_complete_names_list
        if constants.MEGA_PREFIX in name
    }
    has_mega = mega_name != "-"
    if not has_mega and len(mega_candidates) > 1 and custom_utils.is_expand_mega():
        forced_mega_name = custom_utils.search_mega_name(current_board.sequence_names_list)
    current_board.barrier_list = barrier_list
    current_board.mega_name = mega_name if has_mega else forced_mega_name
    current_board.has_mega = has_mega

    if not current_board.has_mega:
        return False
    executed = bool(execute_tapper(current_board, source))
    if executed:
        current_run.tapper_used_last_turn = True
    return executed


def wait_for_board_ready_audio(stop_event, pokemon_list: list[Pokemon], icons_list: List[Icon], has_barriers, source="loop"):
    """Audio-driven settle gate with stale-frame guard and dimming/banner check.

    Returns None if the audio monitor cannot run or disconnects (caller falls back to visual).
    """
    monitor = ensure_audio_monitor_started()
    if monitor is None:
        return None

    is_meowth = bool(custom_utils.is_meowth_stage())
    disruption_countdown = current_run.disruption_countdown
    min_quiet, no_sound_timeout = board_settle.get_audio_settle_delays(
        is_meowth=is_meowth,
        disruption_countdown=disruption_countdown,
    )
    wait_start = time.monotonic()
    cycle_start = wait_start
    last_discarded_sfx_ts = None
    captures = 0
    dim_retries = 0

    while not stop_event.is_set():
        status = "wait"
        while not stop_event.is_set():
            if custom_utils.is_enemy_statused():
                log.debug("Enemy statused toggled on mid-wait; falling back to visual settle")
                return None
            if not monitor.is_running:
                log.warning("Audio monitor stopped mid-wait; falling back to visual settle")
                return None
            now = time.monotonic()
            if (now - wait_start) >= board_settle.AUDIO_MAX_WAIT_SECONDS:
                status = "ready_timeout"
                break
            status = board_settle.evaluate_audio_wait(
                monitor.buffer,
                cycle_start,
                now,
                min_quiet_seconds=min_quiet,
                rms_threshold=board_settle.AUDIO_ACTIVE_RMS_THRESHOLD,
                no_sound_timeout=no_sound_timeout,
                max_wait_seconds=board_settle.AUDIO_MAX_WAIT_SECONDS,
            )
            if status != "wait":
                break
            stop_event.wait(0.05)

        if stop_event.is_set():
            return None, None, time.monotonic() - wait_start, captures

        cap_start = time.monotonic()
        img = adb_utils.get_new_screenshot(local_save=False)
        captures += 1

        on_stage = adb_utils.has_icon_match(
            img,
            constants.ACTIVE_BOARD_IMAGE,
            source,
            "StageMenu",
            extra_timeout=0,
            click=False,
            min_point=8,
        )
        if not on_stage:
            elapsed = time.monotonic() - wait_start
            log.debug(f"Stage ended during audio wait after {elapsed:.2f}s ({captures} capture(s))")
            return img, False, elapsed, captures

        if not current_run.has_drops and custom_utils.is_check_drops_enabled():
            verify_drops_logic(img)

        # Stale-frame guard: discard if any new SFX fired after capture started.
        guard_since = cap_start - 0.1
        if last_discarded_sfx_ts is not None:
            guard_since = max(guard_since, last_discarded_sfx_ts + 1e-6)
        if (
            monitor.is_running
            and not custom_utils.is_enemy_statused()
            and monitor.buffer.had_sound_since(guard_since, board_settle.AUDIO_ACTIVE_RMS_THRESHOLD)
            and (time.monotonic() - wait_start) < board_settle.AUDIO_MAX_WAIT_SECONDS
        ):
            last_sfx = monitor.buffer.last_sound_time(board_settle.AUDIO_ACTIVE_RMS_THRESHOLD)
            if last_sfx is not None:
                last_discarded_sfx_ts = last_sfx
            log.debug("Audio SFX detected after capture start; discarding stale frame and waiting for silence")
            cycle_start = cap_start
            continue

        board_crop = adb_utils.crop_board(img)
        min_row = board_settle.min_row_corner_brightness(board_crop)
        fully_dimmed = board_settle.is_board_fully_dimmed(board_crop)

        if fully_dimmed and custom_utils.is_tapper_active():
            if verify_active_combo(img, source):
                tapped = try_mid_combo_tapper(img, icons_list, pokemon_list, has_barriers, source)
                if tapped:
                    cycle_start = time.monotonic()
                    dim_retries = 0
                    continue

        if (
            min_row < board_settle.BOARD_DIM_CORNER_THRESHOLD
            and dim_retries < board_settle.AUDIO_DIM_MAX_RETRIES
            and (time.monotonic() - wait_start) < board_settle.AUDIO_MAX_WAIT_SECONDS
        ):
            dim_retries += 1
            log.debug(
                f"Board dimmed or banner visible after audio silence "
                f"(min_row={min_row:.1f}, fully_dimmed={fully_dimmed}, retry={dim_retries}); re-checking"
            )
            if stop_event.wait(0.6):
                return None, None, time.monotonic() - wait_start, captures
            cycle_start = time.monotonic()
            continue

        elapsed = time.monotonic() - wait_start
        log.debug(
            f"Board settled via audio in {elapsed:.2f}s "
            f"({captures} capture(s), status={status}, min_row={min_row:.1f}, "
            f"countdown={disruption_countdown}, min_quiet={min_quiet:.2f}s)"
        )
        return img, True, elapsed, captures

    return None, None, time.monotonic() - wait_start, captures


def wait_for_board_ready(stop_event, pokemon_list: list[Pokemon], icons_list: List[Icon], has_barriers, source="loop"):
    """Phase 1: audio-first (when enabled) or board-dimming visual settle gate."""
    if custom_utils.is_audio_settle_enabled():
        if custom_utils.is_enemy_statused():
            log.debug("Enemy statused enabled; using visual board settle instead of audio")
        else:
            audio_res = wait_for_board_ready_audio(
                stop_event,
                pokemon_list,
                icons_list,
                has_barriers,
                source=source,
            )
            if audio_res is not None:
                return audio_res

    wait_start = time.monotonic()
    fast_swipe = bool(custom_utils.is_fast_swipe())
    is_meowth = bool(custom_utils.is_meowth_stage())
    target_initial, min_quiet, use_fast_exit = board_settle.get_visual_settle_params(
        is_meowth=is_meowth,
        fast_swipe=fast_swipe,
        disruption_countdown=current_run.disruption_countdown,
    )

    if current_run.last_swipe_timer is not None:
        since_swipe = custom_utils.time_difference_in_seconds(current_run.last_swipe_timer)
        initial_delay = max(0.0, target_initial - since_swipe)
        if initial_delay > 0.0 and stop_event.wait(initial_delay):
            return None, None, time.monotonic() - wait_start, 0

    tracker = BoardSettleTracker(
        pre_swipe_board=current_run.last_swiped_board_crop,
        tapper_enabled=custom_utils.is_tapper_active(),
        ignore_combo=False,
        fast_exit_on_first_quiet=use_fast_exit,
        min_quiet_seconds=min_quiet,
        now=time.monotonic(),
    )
    banner_retries = 0

    while not stop_event.is_set():
        cap_start = time.monotonic()
        img = adb_utils.get_new_screenshot(local_save=False)
        on_stage = adb_utils.has_icon_match(
            img,
            constants.ACTIVE_BOARD_IMAGE,
            source,
            "StageMenu",
            extra_timeout=0,
            click=False,
            min_point=8,
        )
        if not on_stage:
            elapsed = time.monotonic() - wait_start
            log.debug(f"Stage ended during wait after {elapsed:.2f}s ({tracker.polls} polls)")
            return img, False, elapsed, tracker.polls

        if not current_run.has_drops and custom_utils.is_check_drops_enabled():
            verify_drops_logic(img)

        board_crop = adb_utils.crop_board(img)
        fully_dimmed = board_settle.is_board_fully_dimmed(board_crop)
        min_row = board_settle.min_row_corner_brightness(board_crop)
        decision = tracker.update(board_crop, fully_dimmed, cap_start)

        if (
            decision == SettleDecision.READY
            and min_row < board_settle.BOARD_DIM_CORNER_THRESHOLD
            and banner_retries < 2
        ):
            banner_retries += 1
            decision = SettleDecision.WAIT

        log.debug(
            f"Settle poll #{tracker.polls}: dimmed={fully_dimmed}, min_row={min_row:.1f}, "
            f"fast_swipe={fast_swipe}, fast_exit={use_fast_exit}, "
            f"moving={tracker.last_moving_cells}, max_diff={tracker.last_max_diff:.1f}, "
            f"p90={tracker.last_p90_diff:.1f}, decision={decision.value}"
        )

        if decision == SettleDecision.CHECK_TAPPER:
            tapped = try_mid_combo_tapper(img, icons_list, pokemon_list, has_barriers, source)
            if tapped:
                tracker.reset_after_tapper(time.monotonic())
        elif decision == SettleDecision.READY:
            elapsed = time.monotonic() - wait_start
            log.debug(
                f"Board settled in {elapsed:.2f}s ({tracker.polls} polls, "
                f"last_max_diff={tracker.last_max_diff:.1f}, changed={tracker.board_changed_since_swipe})"
            )
            return img, True, elapsed, tracker.polls

        poll_dt = time.monotonic() - cap_start
        sleep_s = max(0.0, 0.25 - poll_dt)
        if sleep_s > 0.0:
            stop_event.wait(sleep_s)

    return None, None, time.monotonic() - wait_start, tracker.polls


def start_from_helper(
    pokemon_list: list[Pokemon],
    has_barriers,
    root: "ImageSelectorApp" = None, #type: ignore
    source=None,
    create_image=False,
    skip_shuffle_move=False,
    forced_board_image=None,
    forced_swipe_skip=False,
    pre_captured_screen=None,
    pre_checked_on_stage=None,
    wait_time: float = 0.0,
    wait_polls: int = 0,
) -> MatchResult:
    try:
        t_start = time.perf_counter()
        t_cap = 0.0
        t_ocr = 0.0
        t_match = 0.0
        t_ocr_match = 0.0
        t_metal = 0.0
        t_solver = 0.0
        t_swipe = 0.0

        log.debug(f"Starting a new {source} execution")
        icons_list = load_icon_classes(pokemon_list, has_barriers)

        if pre_captured_screen is not None:
            current_screen_image = pre_captured_screen
            current_run.last_screen_image = current_screen_image
            if custom_utils.is_debug_mode_active() or custom_utils.is_extra_debug_active():
                cv2.imwrite(constants.LAST_SCREEN_IMAGE_PATH, current_screen_image)
        else:
            t0 = time.perf_counter()
            current_screen_image = adb_utils.get_new_screenshot()
            t_cap = time.perf_counter() - t0

        current_run.is_combo_active = False

        if skip_shuffle_move:
            return handle_skip_shuffle_move(icons_list, forced_board_image, has_barriers, source)

        if source == "loop":
            result = verify_or_enter_stage(current_screen_image, source, pre_checked_on_stage=pre_checked_on_stage)
            if result is not None:
                return result
        if current_run.first_move and (custom_utils.is_survival_mode() or custom_utils.is_escalation_battle()):
            t0 = time.perf_counter()
            current_screen_image = adb_utils.get_new_screenshot()
            t_cap += time.perf_counter() - t0

        board_settled = pre_captured_screen is not None and not current_run.is_combo_active
        can_swipe = not forced_swipe_skip and is_swipe_enabled(source, board_settled=board_settled)
        if pre_captured_screen is None:
            verify_drops_logic(current_screen_image)
        if not can_swipe and (custom_utils.is_meowth_stage() or not custom_utils.is_tapper_active()):
            return MatchResult()
        initialize_run_flags()

        t_om_start = time.perf_counter()
        def _timed_ocr(img):
            s = time.perf_counter()
            out = get_stage_parameters(img)
            return out, time.perf_counter() - s

        ocr_future = _worker_pool.submit(_timed_ocr, current_screen_image)

        t_m0 = time.perf_counter()
        board_crop = adb_utils.crop_board(current_screen_image)
        cell_list = make_cell_list(board_crop, cell_size=constants.downscale_res[0])
        match_list = match_cell_with_icons(
            icons_list,
            cell_list,
            has_barriers,
            source,
            current_run.is_combo_active,
            current_stage_name="",
            apply_survival_logic=False,
        )
        t_match = time.perf_counter() - t_m0

        (moves_left, current_score, current_stage_name), t_ocr = ocr_future.result()
        t_ocr_match = time.perf_counter() - t_om_start

        if source == "loop" and custom_utils.is_survival_mode():
            survival_mode_custom_logics1(match_list, icons_list, current_stage_name)

        current_board = Board(match_list, pokemon_list, icons_list, current_run.fake_matches, moves_left, current_score, current_stage_name)
        moves_left_int = custom_utils.safe_convert_to_int(current_board.moves_left, -1)
        if not custom_utils.is_timed_stage() and not current_run.is_combo_active:
            t0 = time.perf_counter()
            expected_board, clear_pending = metal_tracker.resolve_expected_board(
                scanned_names=current_board.sequence_names_list,
                moves_left_int=moves_left_int,
                pending_move=current_run.pending_move,
                pre_move_moves_left=current_run.pre_move_moves_left,
                pre_move_board=current_run.pre_move_board,
                last_written_board=current_run.last_written_board,
                last_scan_moves_left=current_run.last_scan_moves_left,
                get_board_fn=socket_utils.get_board,
                apply_move_fn=socket_utils.apply_move,
            )
            if clear_pending:
                current_run.pending_move = None
                current_run.pre_move_moves_left = None
                current_run.pre_move_board = None
            reconciled = metal_tracker.reconcile_metal_board(
                current_board.sequence_names_list,
                expected_board,
                tapper_degraded=current_run.tapper_used_last_turn,
            )
            current_board.board_metal_names = reconciled
            current_run.tapper_used_last_turn = False
            if moves_left_int >= 0:
                current_run.last_scan_moves_left = moves_left_int
            t_metal = time.perf_counter() - t0
        shuffle_config_files.update_shuffle_move_files(current_board, source)

        if verify_and_execute_tapper(source, current_board):
            current_run.tapper_used_last_turn = True
            return MatchResult()

        if not can_swipe:
            log.debug("Skipping Shuffle-Move solver: can_swipe is False")
            return MatchResult()

        t0 = time.perf_counter()
        result = socket_utils.loadNewBoard()
        t_solver = time.perf_counter() - t0

        if can_swipe and custom_utils.is_puzzle_stage():
            can_swipe = execute_puzzle_logic(current_board, current_screen_image, source)

        if source == "loop" and custom_utils.is_survival_mode():
            restart_loop = survival_mode_custom_logics2(current_screen_image, current_board, source, match_list, icons_list)
            if restart_loop:
                return MatchResult()

        if moves_left_int == -1:
            log.warning(f"Could not parse moves_left '{current_board.moves_left}', assuming moves remain")
        if can_swipe and (moves_left_int > 0 or moves_left_int == -1):
            t0 = time.perf_counter()
            swiped = adb_utils.execute_play(result, current_board, source)
            t_swipe = time.perf_counter() - t0
            if swiped:
                current_run.last_swiped_board_crop = board_crop
                r1, c1, r2, c2 = custom_utils.extract_result_position(result)
                if r1 is not None:
                    current_run.pending_move = f"{r1},{c1} -> {r2},{c2}"
                    current_run.pre_move_moves_left = moves_left_int if moves_left_int >= 0 else None
                    current_run.pre_move_board = list(current_board.sequence_names_list)
            if custom_utils.is_debug_mode_active() and swiped:
                save_debug_objects(result, match_list, source == "manual")
        elif not can_swipe:
            log.debug("Skipping swipe: can_swipe is False")
        else:
            log.debug(f"Skipping swipe: moves_left={current_board.moves_left} (parsed={moves_left_int})")

        total = time.perf_counter() - t_start
        log.info(
            f"Timing: total={total:.2f}s (wait={wait_time:.2f}s/{wait_polls}p, "
            f"cap={t_cap:.2f}s, ocr+match={t_ocr_match:.2f}s [ocr={t_ocr:.2f}s, match={t_match:.2f}s], "
            f"metal={t_metal:.2f}s, solver={t_solver:.2f}s, swipe={t_swipe:.2f}s)"
        )

        result_image = None

        if create_image:
            result_image = custom_utils.make_match_image_comparison(result, match_list)

        return MatchResult(result=result, match_image=result_image, match_list=match_list)
    except Exception as ex:
        log.error("Unknown Error in main loop", exc_info=True)  # Logs the full traceback
        log.error("Exception details: %s", traceback.format_exc())  # Optional additional traceback
        # log.error(f"Unknown Error in main loop: {ex}")
        return MatchResult()

def verify_drops_logic(current_screen_image):
    if not current_run.has_drops and custom_utils.is_check_drops_enabled():
        if adb_utils.check_if_has_drops(current_screen_image):
            current_run.has_drops = True

def execute_puzzle_logic(current_board: Board, current_screen_image, source):
    stage = adb_utils.get_current_stage_name(current_screen_image)
    result = move_data.get_result(stage, current_board.moves_left)
    if result:
        result_text = f'{result.get("From")} -> {result.get("To")}'
        log.info(f"Executing Puzzle Solver from stage {stage} and move {current_board.moves_left}")
        log.info(result_text)
        adb_utils.execute_play(result_text, current_board, source)
        return False
    return True

def survival_mode_custom_logics1(match_list, icons_list, current_stage_name):
    if current_stage_name == "Munna":
        mask_already_existant_matches(match_list, icons_list)

def survival_mode_custom_logics2(original_image, current_board, source, match_list, icons_list):


    if not current_run.survival_mode_current_stage_loop_count > 200:
        current_run.survival_mode_current_stage_loop_count+= 1
    else:
        log.error("ENTERED ON THE 200 LOOP COUNT LOGIC")
        current_run.survival_mode_current_stage_loop_count = 0

        original_move_number = custom_utils.safe_convert_to_int(adb_utils.get_moves_left(original_image))
        results = socket_utils.loadNewBoard("getAllResults")
        pattern = r'\d+,\d+\s*->\s*\d+,\d+'
        matches = re.findall(pattern, results)

        for match in matches:
            adb_utils.execute_play(match, current_board, source)
            log.info("trying to make a new move")
            new_image = adb_utils.get_new_screenshot()
            new_move_number = custom_utils.safe_convert_to_int(adb_utils.get_moves_left(new_image))
            if new_move_number != original_move_number:
                log.info("move made with success, exiting logic")
                return True
        return False

def first_move_survival_test(stage_name):
    if stage_name == "Snorlax":
        log.info("Executando a lógica para a fase do Snorlax")
        adb_utils.execute_play("4,1 -> 4,2", None, "loop")
        time.sleep(3)
        adb_utils.execute_play("4,6 -> 4,5", None, "loop")
        time.sleep(3)
    if stage_name == "Tangrowth":
        log.info("Executando a lógica para a fase do Tangrowth")
        adb_utils.execute_play("1,2 -> 3,4", None, "loop")
        time.sleep(3)


        #     #Alterar o Shuffle Move para pegar a lista de jogadas


        #     initial_moves = get_moves_left(original_image)

        #     if if_has_mega():
        #         try_a_mega_match()
            

        #     execute_move_on_non_freeze_cells() #Check moves number on every try

        #     if final_moves == initial_moves:
        #         execute_move_on_all_cells()

        # print()