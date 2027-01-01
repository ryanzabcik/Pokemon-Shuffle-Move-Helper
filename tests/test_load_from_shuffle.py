import importlib.util
import logging
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

APP_DIR = Path(__file__).resolve().parent.parent / "app"


def _load_module():
    constants_path = APP_DIR / "src" / "constants.py"
    constants_spec = importlib.util.spec_from_file_location("src.constants", constants_path)
    constants_mod = importlib.util.module_from_spec(constants_spec)
    constants_spec.loader.exec_module(constants_mod)

    custom_utils_stub = types.ModuleType("src.custom_utils")
    custom_utils_stub.mega_list = []
    custom_utils_stub.load_file_as_list = mock.MagicMock(return_value=[])

    log_utils_stub = types.ModuleType("src.log_utils")
    logger = logging.getLogger("test_load_from_shuffle")
    logger.addHandler(logging.NullHandler())
    log_utils_stub.get_logger = lambda: logger

    execution_variables_stub = types.ModuleType("src.execution_variables")
    execution_variables_stub.current_run = types.SimpleNamespace(
        current_stage="",
        current_strategy="",
        has_modifications=False,
        survival_mode_current_team="",
    )

    src_stub = types.ModuleType("src")
    src_stub.constants = constants_mod
    src_stub.custom_utils = custom_utils_stub
    src_stub.log_utils = log_utils_stub
    src_stub.execution_variables = execution_variables_stub

    module_path = APP_DIR / "src" / "load_from_shuffle.py"
    spec = importlib.util.spec_from_file_location("load_from_shuffle_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(
        sys.modules,
        {
            "src": src_stub,
            "src.constants": constants_mod,
            "src.custom_utils": custom_utils_stub,
            "src.log_utils": log_utils_stub,
            "src.execution_variables": execution_variables_stub,
        },
    ):
        spec.loader.exec_module(module)
    return module, constants_mod, execution_variables_stub.current_run


load_from_shuffle, constants, current_run = _load_module()


class FakeVar:
    def __init__(self, value=False):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class FakeRoot:
    def __init__(self, has_barriers=True, meowth_37=False):
        self.frame3_1_top_1_2_var_control_barrier = FakeVar(has_barriers)
        self.switches = {
            "has_barriers": has_barriers,
            "meowth_37": meowth_37,
            "survival_mode": False,
            "mega_boosted_score": False,
        }
        self.activated = []
        self.disabled = []
        self.inserted = []
        self.reveal_called = False
        self.stage_combobox = mock.MagicMock()
        self.strategy_combobox = mock.MagicMock()
        self.master = mock.MagicMock()

    def destroy_selected_pokemons(self):
        pass

    def activate_switch(self, custom_id):
        self.activated.append(custom_id)
        self.switches[custom_id] = True
        if custom_id == "has_barriers":
            self.frame3_1_top_1_2_var_control_barrier.set(True)

    def disable_switch(self, custom_id, update_view=False):
        self.disabled.append(custom_id)
        self.switches[custom_id] = False
        if custom_id == "has_barriers":
            self.frame3_1_top_1_2_var_control_barrier.set(False)

    def insert_image_widget(self, image_name, skip_barrier=False, stage_added=False):
        self.inserted.append((image_name, skip_barrier, stage_added))

    def reveal_or_hide_barrier_img(self):
        self.reveal_called = True


class FakeListbox:
    def __init__(self, index):
        self._index = index

    def curselection(self):
        return (self._index,)


class TestTeamLoaderStage37(unittest.TestCase):
    def _make_loader(self, teams, selected_index, root):
        loader = load_from_shuffle.TeamLoader.__new__(load_from_shuffle.TeamLoader)
        loader.root = root
        loader.teams = teams
        loader.listbox = FakeListbox(selected_index)
        loader.withdraw = mock.MagicMock()
        loader.update_idletasks = mock.MagicMock()
        loader.destroy = mock.MagicMock()
        return loader

    def test_loading_stage_37_enables_meowth_37_and_disables_has_barriers(self):
        root = FakeRoot(has_barriers=True, meowth_37=False)
        team = load_from_shuffle.TeamData("037", ["Conkeldurr", "_Coin"], ["_Coin"])
        loader = self._make_loader([team], 0, root)

        loader.on_double_click()

        self.assertEqual(current_run.current_stage, "037")
        self.assertIn("meowth_37", root.activated)
        self.assertIn("has_barriers", root.disabled)
        self.assertTrue(root.switches["meowth_37"])
        self.assertFalse(root.switches["has_barriers"])
        self.assertFalse(root.reveal_called)

    def test_loading_other_stage_does_not_toggle_meowth_37_or_has_barriers(self):
        root = FakeRoot(has_barriers=True, meowth_37=False)
        team = load_from_shuffle.TeamData("NORMAL", ["Arceus"], [])
        loader = self._make_loader([team], 0, root)

        loader.on_double_click()

        self.assertEqual(current_run.current_stage, "NORMAL")
        self.assertNotIn("meowth_37", root.activated)
        self.assertNotIn("has_barriers", root.disabled)
        self.assertFalse(root.switches["meowth_37"])
        self.assertTrue(root.switches["has_barriers"])
        self.assertTrue(root.reveal_called)

    def test_loading_survival_mode_still_disables_meowth_37(self):
        root = FakeRoot(has_barriers=True, meowth_37=True)
        team = load_from_shuffle.TeamData(constants.SURVIVAL_MODE, ["Beedrill"], [])
        loader = self._make_loader([team], 0, root)

        loader.on_double_click()

        self.assertEqual(current_run.current_stage, constants.SURVIVAL_MODE)
        self.assertIn("meowth_37", root.disabled)
        self.assertNotIn("has_barriers", root.disabled)
        self.assertFalse(root.switches["meowth_37"])


if __name__ == "__main__":
    unittest.main()
