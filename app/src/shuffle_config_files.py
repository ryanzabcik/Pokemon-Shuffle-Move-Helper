from pathlib import Path
from src import adb_utils, constants, log_utils
from src import custom_utils
from src.discord import pokemon_names
from src.execution_variables import current_run
from src.classes import Pokemon, Board
import re

log = log_utils.get_logger()

CROW = "false,false,false,false,false,false"
KEYS_LIST = ','.join(['0', '1', '2', '3', '4', '5', '6', '7', '8', '9', 'a', 'b', 'c', 'd', 'e','f', 'g', 'h', 'i', 'j', 'k', 'l', 'm', 'n', 'o',
                    'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z'])
MEGA_NOT_ACTIVATED = "0"
MEGA_ACTIVATED = "99"

pattern = re.compile(r'^\d+(,\d+){2,}')

PREFERENCES_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "preferences.txt")
BOARD_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "boards", "board.txt")
TEAMS_DATA_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "teamsData.txt")
GRADING_MODES_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "gradingModes.txt")
STAGES_PATH = Path.joinpath(Path.home(), "Shuffle-Move", "config", "stages_mobile.txt")

stages_dict: dict[str, str] = {}
custom_utils.verify_shuffle_file(BOARD_PATH)
custom_utils.verify_shuffle_file(TEAMS_DATA_PATH)
custom_utils.verify_shuffle_file(GRADING_MODES_PATH)

def get_current_stage_and_team(expand_megas=False):

    stage_name = "NONE"
    lines = custom_utils.read_text_lines(BOARD_PATH)
    for line in lines:
        if "STAGE" in line:
            stage_name = line.split(" ")[-1].strip()
            break
    return get_team_from_stage_name(stage_name, expand_megas), stage_name

def get_team_from_stage_name(stage_name, expand_megas=False):
    if stage_name == constants.SURVIVAL_MODE:
        return get_team_from_config_file_line(constants.SURVIVAL_TEAM_STRING, expand_megas)
    current_stage_string = f"TEAM {stage_name}"
    lines = custom_utils.read_text_lines(TEAMS_DATA_PATH)
    for i, line in enumerate(lines):
        if line.lower().startswith(current_stage_string.lower()):
            return get_team_from_config_file_line(line.strip(), expand_megas)

def get_team_from_config_file_line(line, expand_megas) -> list[Pokemon]:
    if line.startswith(("TEAM", "STAGE")):
        values_list = line.split()[2:]
    else:
        values_list = line.split()
    values_list = [item for item in values_list if not pattern.match(item)]
    if len(values_list) == 1 or values_list[1] == "-":
        current_team = values_list[0].split(",")
    else:
        current_team = values_list[0].split(",") + [f"{constants.MEGA_PREFIX}{values_list[1]}"]
    if len(values_list) == 3:
        stage_added = values_list[2].split(",")
    else:
        stage_added = []
    final_team = []
    for pokemon_name in current_team:
        is_stage_added = (
            pokemon_name in stage_added
            or f"_{pokemon_name}" in stage_added
            or (pokemon_name == "Air" and ("_Empty" in stage_added or "Empty" in stage_added))
        )
        pokemon = Pokemon(pokemon_name, False, is_stage_added)
        if pokemon not in final_team:
            final_team.append(pokemon)
        mega_name = f"{constants.MEGA_PREFIX}{pokemon.name}"
        if expand_megas:
            if mega_name in pokemon_names.original_names_set and mega_name not in final_team:
                final_team.append(Pokemon(mega_name, False, False))
    return final_team

def update_shuffle_move_files(current_board: Board, source=None, stage=None):
    mega_activated = MEGA_NOT_ACTIVATED

    board_names_source = current_board.board_metal_names or current_board.sequence_names_list
    names_list, barrier_list, mega_name = process_pokemon_names_list(board_names_source)
    complete_names_list, _, forced_mega_name = process_pokemon_names_list(current_board.original_complete_names_list)
    mega_candidates = {
        name.split(constants.MEGA_PREFIX, 1)[1]
        for name in current_board.original_complete_names_list
        if constants.MEGA_PREFIX in name
    }
    if mega_name == "-" and len(mega_candidates) > 1 and custom_utils.is_expand_mega():
        forced_mega_name = custom_utils.search_mega_name(current_board.sequence_names_list)
    current_board.barrier_list = barrier_list
    if mega_name == "-":
        mega_name = forced_mega_name
    else:
        mega_activated = MEGA_ACTIVATED
    current_board.mega_name = mega_name
    
    if custom_utils.is_survival_mode() or current_run.current_stage == constants.RANDOM or current_run.current_stage == constants.SURVIVAL_MODE or custom_utils.is_escalation_battle():
        stage = get_stage_shuffle_move_id(current_board.stage_name)
        log.info(f"Current Stage: {current_run.survival_mode_current_stage} - {current_run.survival_current_stage_info.get('Stage Text')} - {current_board.stage_name} - {current_run.remaining_moves} moves remaining")
        update_teams_file(complete_names_list, mega_name, current_board.extra_supports_list, current_run.current_stage)
        update_teams_file(complete_names_list, mega_name, current_board.extra_supports_list, current_run.stage_shuflle_move_id)
    update_board_file(names_list, barrier_list, mega_activated, stage)
    current_run.last_written_board = list(names_list)
    update_preferences(current_board.current_score, current_board.moves_left, current_run.escalation_stage_number)
    if current_run.has_modifications or source == "bot":
        update_teams_file(complete_names_list, mega_name, current_board.extra_supports_list, stage)
        update_gradingModes_file(source, mega_activated, current_board)
        if custom_utils.custom_utils.is_survival_mode():
            if not current_run.survival_mode_current_team:
                current_run.survival_mode_current_team = ",".join(sorted(set(complete_names_list) - set(current_board.extra_supports_list) - set(constants.NON_POKEMON_NAMES_LIST)))
        current_run.has_modifications = False
    elif custom_utils.is_meowth_stage():
        update_gradingModes_file(source, mega_activated, current_board)
    elif current_run.current_strategy == constants.GRADING_MEGA_PROGRESS:
        update_gradingModes_file(source, mega_activated, current_board)
    has_mega = mega_activated == MEGA_ACTIVATED
    current_board.has_mega = has_mega
    return

def get_stage_shuffle_move_id(stage_name, get_stage_name=False):
    global stages_dict
    if len(stages_dict) == 0:
        stages_dict = load_stages_dict()
    exact_value = stages_dict.get(stage_name)
    if exact_value:
        if get_stage_name:
            return stage_name
        return exact_value
    similar_key = custom_utils.find_similar_key(stage_name, stages_dict)
    if similar_key:
        if get_stage_name:
            return similar_key
        return stages_dict.get(similar_key)
    else:
        return "NONE"

    

def load_stages_dict():
    stage_dict = {}
    for line in custom_utils.read_text_lines(STAGES_PATH):
        if line.startswith('STAGE'):
            words = line.strip().split()
            if len(words) >= 3:
                key, value = words[2], words[1]
                if key not in stage_dict:
                    stage_dict[key] = value
    return stage_dict

def process_pokemon_names_list(original_names_list):
    names_list = []
    barrier_list = []
    mega_counts = {}

    for name in original_names_list:
        if "Barrier_" in name:
            name = name.split("Barrier_")[1]
            barrier_list.append("true")
        else:
            barrier_list.append("false")
        if constants.MEGA_PREFIX in name:
            new_name = name.split(constants.MEGA_PREFIX)[1]
            names_list.append(new_name)
            mega_counts[new_name] = mega_counts.get(new_name, 0) + 1
        else:
            names_list.append(name)
    mega_name = max(mega_counts, key=mega_counts.get) if mega_counts else "-"
    return names_list, barrier_list, mega_name

def update_current_stage(current_stage):
    lines = custom_utils.read_text_lines(BOARD_PATH)
    for i, line in enumerate(lines):
        if line.startswith("STAGE"):
            # Replace the line
            lines[i] = f"STAGE {current_stage}\n"
            break
    with open(BOARD_PATH, 'w', encoding="utf-8") as file:
        file.writelines(lines)
    return

def update_preferences(current_score=0, moves_left=5, escalation_stage_number=None):
    preferences = {}
    moves_left_str = re.sub(r'\D', '', str(moves_left)) if moves_left is not None else ""
    if moves_left_str and int(moves_left_str) > 0:
        preferences["INTEGER STAGE_MOVES_REMAINING"] = moves_left_str

    if current_score is not None and str(current_score) != "":
        score_str = re.sub(r'\D', '', str(current_score))
        if score_str:
            preferences["INTEGER STAGE_CURRENT_SCORE"] = score_str

    if escalation_stage_number:
        esc_str = re.sub(r'\D', '', str(escalation_stage_number))
        if esc_str and int(esc_str) > 0:
            preferences["INTEGER ESCALATION_LEVEL"] = esc_str

    if not preferences:
        return

    lines = custom_utils.read_text_lines(PREFERENCES_PATH)

    for key, value in preferences.items():
        new_line = f"{key} {value}\n"
        found = False
        new_lines = []
        for line in lines:
            if line.startswith(f"{key} "):
                if not found:
                    new_lines.append(new_line)
                    found = True
                # Drop any duplicate entries for the same key.
            else:
                new_lines.append(line)
        if not found:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"
            new_lines.append(new_line)
        lines = new_lines

    with open(PREFERENCES_PATH, 'w', encoding="utf-8") as file:
        file.writelines(lines)

def update_board_file(names_list, barrier_list, mega_activated, stage):
    if not stage:
        stage = current_run.current_stage
    board_file_content = f"""STAGE {stage}
MEGA_PROGRESS {mega_activated}
STATUS NONE
STATUS_DURATION 0
ROW_1 {",".join(names_list[0:6])}
FROW_1 {",".join(barrier_list[0:6])}
CROW_1 {CROW}
ROW_2 {",".join(names_list[6:12])}
FROW_2 {",".join(barrier_list[6:12])}
CROW_2 {CROW}
ROW_3 {",".join(names_list[12:18])}
FROW_3 {",".join(barrier_list[12:18])}
CROW_3 {CROW}
ROW_4 {",".join(names_list[18:24])}
FROW_4 {",".join(barrier_list[18:24])}
CROW_4 {CROW}
ROW_5 {",".join(names_list[24:30])}
FROW_5 {",".join(barrier_list[24:30])}
CROW_5 {CROW}
ROW_6 {",".join(names_list[30:36])}
FROW_6 {",".join(barrier_list[30:36])}
CROW_6 {CROW}
"""
    with open(BOARD_PATH, 'w', encoding="utf-8") as file:
        file.write(board_file_content)

def update_teams_file_with_pokemon_list(pokemon_list, stage_name):
    names_list, _, mega_name = process_pokemon_names_list([pokemon.name for pokemon in pokemon_list])
    return update_teams_file(names_list, mega_name, [], stage_name)
    

def update_teams_file(names_list, mega_name, extra_supports_list, stage):
    if not stage:
        stage = current_run.current_stage
    move_string = f"TEAM {stage} {','.join(sorted(set(names_list)))} {KEYS_LIST} {mega_name} {','.join(sorted(set(extra_supports_list)))}\n"
    return update_teams_file_with_move_string(move_string, stage)

def update_teams_file_with_move_string(move_string, stage_name):
    team_stage_string = f"TEAM {stage_name} "
    lines = custom_utils.read_text_lines(TEAMS_DATA_PATH)

    found = False
    # Find the line with the specified prefix
    for i, line in enumerate(lines):
        if line.startswith(team_stage_string):
            # Replace the line
            lines[i] = move_string
            found = True
            break
    if not found:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(move_string)
    # Write the modified content back to the file
    with open(TEAMS_DATA_PATH, 'w', encoding="utf-8") as file:
        file.writelines(lines)
    if custom_utils.custom_utils.is_survival_mode() and stage_name != constants.SURVIVAL_MODE:
        new_stage_name = constants.SURVIVAL_MODE
        new_move_string = move_string.replace(team_stage_string, f"TEAM {new_stage_name} ")
        update_teams_file_with_move_string(new_move_string, new_stage_name)
    return move_string

def update_gradingModes_file(source, mega_activated, current_board):
    if source == "bot":
        strategy = constants.GRADING_DISRUPTION_BOOSTED_SCORE
    elif custom_utils.is_meowth_stage():
        moves_left_int = custom_utils.safe_convert_to_int(current_board.moves_left, -1)
        if 0 <= moves_left_int <= 2:
            strategy = '037MeowthEndGame'
        elif moves_left_int > 2:
            strategy = '037MeowthEarlyGame'
        elif current_run.current_strategy in ('037MeowthEarlyGame', '037MeowthEndGame'):
            strategy = current_run.current_strategy
        else:
            strategy = '037MeowthEarlyGame'
        current_run.current_strategy = strategy
        try:
            root = current_run.root
            if root is not None and hasattr(root, "strategy_combobox_var"):
                display_strategy = constants.move_strategy.get(strategy, strategy)
                if hasattr(root, "enqueue_ui"):
                    root.enqueue_ui(lambda s=display_strategy: root.strategy_combobox_var.set(s))
                elif hasattr(root, "master"):
                    root.master.after(0, lambda s=display_strategy: root.strategy_combobox_var.set(s))
        except Exception:
            pass
    else:
        strategy = current_run.current_strategy
    if strategy == constants.GRADING_MEGA_PROGRESS and mega_activated == MEGA_ACTIVATED:
        strategy = constants.GRADING_DISRUPTION_BOOSTED_SCORE
    if not custom_utils.is_meowth_stage() and custom_utils.use_mega_boosted_score() and mega_activated == MEGA_ACTIVATED:
        strategy = constants.GRADING_MEGA_BOOSTED_SCORE

    prefix_to_replace = "STRING CURRENT_MODE"
    new_line = f"STRING CURRENT_MODE {strategy}\n"
    has_modifications = False
    found = False
    lines = custom_utils.read_text_lines(GRADING_MODES_PATH)
    updated_lines = []

    for line in lines:
        if line.startswith(f"{prefix_to_replace} ") or line.rstrip() == prefix_to_replace:
            if not found:
                updated_lines.append(new_line)
                if line != new_line:
                    has_modifications = True
                found = True
            else:
                has_modifications = True
        else:
            updated_lines.append(line)

    if not found:
        if updated_lines and not updated_lines[-1].endswith("\n"):
            updated_lines[-1] += "\n"
        updated_lines.append(new_line)
        has_modifications = True

    if has_modifications:
        with open(GRADING_MODES_PATH, 'w', encoding="utf-8") as file:
            file.writelines(updated_lines)
        log.info(f"Updated Shuffle-Move grading mode to: {strategy}")
    return