# Shuffle-Move & Shuffle-Move-Helper Enhancement Plan

> [!IMPORTANT]
> **Status:** **Part 1 (Phases 1 & 2 — Metal Block Countdown Tracking) and Helper performance/settle optimizations are implemented.** Phases 3 & 4 (Persistent User Assets, Barrier Fallback/Purity Auto-Save, Stage Disruption Hint Table, Special Stage Resolver, and Hybrid Auto-Team Correction) remain planned/pending.
> - `d:\Git\Shuffle-Move` (Java 8 / Maven / Swing) — Phase 1 completed
> - `d:\Git\Shuffle-Move-Helper` (Python 3.11 / CustomTkinter / OpenCV / MediaPipe / ADB / Tesseract) — Phase 2 & execution optimizations completed; Phases 3 & 4 pending

---

## Goals & Constraints

1. **Metal Block Countdown Tracking:** Have Shuffle-Move execute each confirmed ADB move (decrementing `Metal`/`Metal_5` → `Metal_4` → `Metal_3` → `Metal_2` → `Metal_1` → `Air`), then reconcile Helper's board scan against Shuffle-Move's post-move state so countdowns decrement reliably while still honoring manual user corrections in Shuffle-Move.
2. **Hybrid Missing Non-Support Pokémon Detection:** Build a stage-disruption hint table from the community guide spreadsheet (`Pokemon_Shuffle_Guide.xlsx`, treated as a **hint**, never ground truth). Automatically add a visually confirmed out-of-team disruption Pokémon when the stage is identified and the guide hints at that disruption; otherwise fall back to user confirmation.
3. **Hard Guard for Manual / EX Assist Mode (`adb_move == False`):** Disable automatic team correction completely whenever `adb_move` is OFF (e.g., EX stages or manual play where Helper is only used for Shuffle-Move suggestions).
4. **Barrier Detection, Purity-Gated Auto-Save, & Build Persistence:** Prevent missing `assets/icons_barrier/` images from causing infinite loops; auto-save newly captured barrier icons **only when pure** (no barrier "shine" sweep and no Pokémon idle dilation/rotation), otherwise notify the user to add manually; and persist user/auto-captured icons outside the unzipped `build.ps1` bundle so rebuilds never wipe them.
5. **Special Stage Detection Feasibility:** Evaluate how reliably Special Stages can be identified on screen and mapped to disruption hints, and define a phased design.

---

## Completed Progress & Recent Optimizations

### Part 1: Metal Block Countdown Tracking (Phases 1 & 2 — Completed)
- **`Shuffle-Move` (`beb7b0a`):** Added `doSelectedMoveQuiet()`, `loadAllForSocket()` (fixing the unchanged-board `loadNewBoard` hang), `serializeBoard()`, socket commands `applyMove`, `getBoard`, and `getAllResults` in [ShuffleController.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleController.java) and [ShuffleModel.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleModel.java), plus JUnit coverage in [MetalCountdownSocketTest.java](file:///d:/Git/Shuffle-Move/src/test/java/shuffle/test/fwk/MetalCountdownSocketTest.java).
- **`Shuffle-Move-Helper` (`5a54a55`, `ff9d90a`):** Added stdlib-only [metal_tracker.py](file:///d:/Git/Shuffle-Move-Helper/app/src/metal_tracker.py) with column-wise bottom-to-top DP reconciliation, move confirmation, manual-edit preservation, manual execution / F2 hotkey / loop-pause state retention (`keep_metal=True`), cold-start live-board adoption, new-stage reset detection, and unreadable-moves fallback; integrated into [socket_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/socket_utils.py), [execution_variables.py](file:///d:/Git/Shuffle-Move-Helper/app/src/execution_variables.py), [classes.py](file:///d:/Git/Shuffle-Move-Helper/app/src/classes.py), [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py), [custom_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/custom_utils.py), [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py), and [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py), with 18 unit tests in [test_metal_tracker.py](file:///d:/Git/Shuffle-Move-Helper/tests/test_metal_tracker.py).

### Execution Loop & Recognition Optimizations (Completed in `Shuffle-Move-Helper`)
- **Board-Settle State Machine (`67b6d02`, `6b72e27`, `5fa3d84`, `50a9924`, `fa2f744`):** Added [board_settle.py](file:///d:/Git/Shuffle-Move-Helper/app/src/board_settle.py) (`BoardSettleTracker`) using glint/wobble-resistant blurred BGR 7×7 pooled cell-motion diffing, dimming/banner detection (`is_board_fully_dimmed`, `min_row_corner_brightness`), rejected-swipe fast-exit, `Fast Swipe` settle routing, and a lightweight in-memory mid-combo Tapper path (`try_mid_combo_tapper`), covered by [test_board_settle.py](file:///d:/Git/Shuffle-Move-Helper/tests/test_board_settle.py).
- **Audio-First Settle Gate (`5d60849`, `724dcad`, `e6d3fd6`, `97bc895`):** Added optional `scrcpy-server` real-time 50ms PCM audio monitor ([audio_capture.py](file:///d:/Git/Shuffle-Move-Helper/app/src/audio_capture.py)) with stale-frame guard, banner retry, automatic visual settle fallback, Extra-tab `audio_settle` switch, and UI/logging deadlock fixes ([log_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/log_utils.py), [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py)), covered by [test_audio_settle.py](file:///d:/Git/Shuffle-Move-Helper/tests/test_audio_settle.py).
- **Persistent Worker Loop & Two-Phase Execution (`67b6d02`):** Replaced `master.after` thread-spawning with a single daemon worker (`_execution_loop_worker`) using a `threading.Event` and generation counter, marshaled UI updates onto the Tk main thread, removed blind post-move and Meowth sleeps, skipped `loadNewBoard()` when `can_swipe` is `False`, and added per-turn timing logs.
- **Fast Capture, Disk I/O, OCR Caching, & Vectorized Icon Matching (`67b6d02`, `6b72e27`, `e89cc4b`):** Added auto-probed raw `RGBA_8888` vs direct-PNG `screencap` (`adb_run_screenshot_cv2`) with multi-display discovery, in-memory `last_screen_image` (skipping `last_screen.png` writes unless debug is on), blank-mask OCR early-exit, HUD crop-diff and per-stage OCR caching overlapped with cell matching via `ThreadPoolExecutor`, single-pass `768×768` board resize, and L2-normalized vectorized matching (`_icon_matrix_cache` + `match_cells_vectorized`).

> [!TIP]
> **Synergy with remaining Phases 3 & 4:** Vectorized `_icon_matrix_cache` / `match_cells_vectorized` simplifies adding center-crop and full-catalog lookups; fast `adb_run_screenshot_cv2()` keeps the 3-frame barrier purity burst low-latency; and per-stage OCR caching already handles `stage_name`, `stage_shuflle_move_id`, and `escalation_stage_number`.

---

## Architecture Overview

```mermaid
flowchart TD
    A["ADB Screenshot"] --> B["Stage Identification (Stage No / StageName / Moves)"]
    A --> C["Board Crop & 36-Cell Classification"]
    B --> D["Disruption Hint Lookup (stage_disruptions.json)"]
    C --> E{"Low-Confidence or White-Border Cells?"}
    E -->|"Barrier w/o Template"| F["Center-Crop Classifier + Purity Gate"]
    F -->|"Pure"| G["Auto-Save to Persistent User Assets"]
    F -->|"Impure"| H["Use In-Memory Match + Notify User"]
    E -->|"Out-of-Team Candidate"| I{"adb_move ON?"}
    I -->|"OFF"| J["Skip Auto Team Correction"]
    I -->|"ON"| K{"Visual Match + Stage Hint Agree?"}
    K -->|"Yes"| L["Auto-Add Stage-Added Pokemon & Re-Scan"]
    K -->|"No / Unknown Stage"| M["Prompt User Confirmation (UI Thread)"]
    C --> N["Reconcile Metal Countdowns vs Shuffle-Move State"]
    N --> O["Write board.txt -> Socket loadNewBoard"]
    O --> P["ADB Swipe -> Confirm Move Applied"]
    P -->|"Confirmed"| Q["Socket applyMove -> Shuffle-Move Quiet Step"]
    Q --> R["Fetch Post-Move Metal Grid via getBoard"]
```

---

## Part 1: Metal Block Countdown Tracking *(Completed)*

### Why This Works Cleanly in Shuffle-Move Already
Shuffle-Move already implements full metal countdown mechanics:
- [Species.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/data/Species.java#L59-L73) defines `METAL`, `METAL_5`, `METAL_4`, `METAL_3`, `METAL_2`, and `METAL_1` in `FIXED_SPECIES` (all using `Effect.METAL` and numbered icons `metalIc_1.png`–`metalIc_5.png` in [icons.txt](file:///d:/Git/Shuffle-Move/src/main/resources/config/defaults/icons.txt#L1061-L1066)).
- [SimulationTask.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/data/simulation/SimulationTask.java#L239-L263) decrements `Metal`/`Metal_5` → `Metal_4` → `Metal_3` → `Metal_2` → `Metal_1` and erases `Metal_1` (shattering adjacent `Wood`) whenever `move != null && move.size() >= 4`. Settle-board (`move == null`) leaves metal counters untouched.
- [SimulationState.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/data/simulation/SimulationState.java#L176-L186) produces `getResultBoard()` with surviving tiles gravity-settled and skyfall gaps set to `Species.AIR`.
- [BoardManager.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/config/manager/BoardManager.java#L137-L154) loads `Metal_1`–`Metal_5` directly from `board.txt` without needing them added to `teamsData.txt`.

### 1.1 Shuffle-Move (Java) Changes
1. **Fix existing `loadNewBoard` hang bug** in [ShuffleController.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleController.java#L196-L245):
   - Currently `loadNewBoard` calls `startFakeProcessing()` then `loadAll()`; if `board.txt` and configs have no diff, `loadAllData()` returns `false`, `setDataChanged()` is skipped, and `isProcessing()` stays `true` until Helper's 50-second socket timeout.
   - Fix: if `loadAll()` returns `false`, immediately clear fake-processing (or force `setDataChanged()`) so the socket always returns promptly.
2. **Add quiet move execution (`doSelectedMoveQuiet`)** in [ShuffleModel.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleModel.java#L1009-L1042) and [ShuffleController.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleController.java#L543-L553):
   - Unlike interactive `doSelectedMove()`, this variant runs on the Swing EDT, validates that the selected `SimulationResult` matches the expected move coordinates, applies `result.getBoard()` to `BoardManager`, updates `undoStack` / moves / score, and repaints — **without** calling `getFrame().toFront()` (no focus stealing) and **without** calling `setDataChanged()` (avoids wasting CPU simulating the `Air`-filled intermediate board).
3. **Add socket commands** in [ShuffleController.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleController.java#L196-L245):
   - `applyMove r1,c1 -> r2,c2`: invokes `doSelectedMoveQuiet` on the EDT, returns `OK` + serialized post-move 6×6 species grid (or `ERR:<reason>` if no matching result is selected).
   - `getBoard`: returns the current live 6×6 species grid (and frozen flags) directly from `BoardManager` on the EDT. This lets Helper see any **manual edits** the user made in Shuffle-Move between turns!
   - *(Optional cleanup)* Implement `getAllResults` (already referenced in [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py#L596)) so Survival Mode's 200-loop fallback works instead of hanging.

### 1.2 Shuffle-Move-Helper (Python) Changes
1. **Socket helpers** in [socket_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/socket_utils.py):
   - Add `apply_move(move_str)` and `get_board()` returning a parsed 36-element list of species names (with graceful fallback to `None` if talking to an older Shuffle-Move build).
2. **Confirm move actually executed before calling `applyMove`**:
   - In [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py#L541-L551) and [execution_variables.py](file:///d:/Git/Shuffle-Move-Helper/app/src/execution_variables.py), record `pending_move`, `pre_move_moves_left`, and `pre_move_board` when `adb_utils.execute_play(...)` swipes.
   - On the next scan (once combo has finished and the board is settled), confirm the move occurred if **either** `moves_left` decreased by 1 **or** the board changed materially (for timed/unreadable-moves cases). Only then call `socket_utils.apply_move(pending_move)` — preventing phantom decrements on rejected/frozen swipes.
   - **Tapper caveat:** When Mega Tapper (`execute_tapper`) fires, taps erase arbitrary cells unknown to Shuffle-Move's single-swap simulation; mark the post-move metal prediction as degraded (only preserve counters for untouched columns where metal count did not drop unexpectedly).
3. **Reconcile scanned Metal cells against Shuffle-Move's board (instead of blindly keeping stale cells)**:
   - Why **reconcile** instead of "only scan the gaps":
     - A skyfall combo can clear extra matches beneath a metal block, making the block fall *lower* than Shuffle-Move's single-swap prediction.
     - A disruption can spawn *new* metal blocks (`Metal_5`) or overwrite an existing metal block (resetting its counter to `5`, which the user may manually fix in Shuffle-Move).
     - An ability (Block Smash+ / Mega Aerodactyl / Steelix) or `Metal_1` expiration can remove metal blocks unexpectedly.
   - **Algorithm (per column `c ∈ 0..5`, bottom-to-top):**
     1. Fetch Shuffle-Move's current live board via `getBoard` (this captures both `applyMove`'s decremented state AND any manual edits the user made in Shuffle-Move's UI!).
     2. Check if the user manually edited metal counters since Helper's last `board.txt` write (compare `getBoard` against `last_written_board` before `applyMove`; if modified, treat Shuffle-Move's live counters as authoritative for those cells).
     3. For each column `c`, pair the scanned `Metal` cells with expected surviving `Metal_k` (`k ∈ 1..4`) cells from Shuffle-Move's post-move board:
        - **Exact match / downward gravity shift:** If column `c` has `m_exp` expected surviving metal blocks (ordered bottom-to-top) and `m_scan` scanned metal blocks:
          - If `m_scan == m_exp` and every scanned metal row `r_scan >= r_exp` (stayed put or fell down due to extra skyfall combos): assign each scanned block its paired `Metal_k` counter!
          - If `m_scan > m_exp` (disruption added `m_scan - m_exp` new metal blocks): match existing blocks at identical or gravity-consistent rows bottom-to-top, and assign newly spawned blocks `Metal` (`Metal_5`).
          - If `m_scan < m_exp` (extra blocks erased by Block Smash / Mega / skyfall): match surviving blocks by closest monotonic row (`r_scan >= r_exp`), keeping their decremented `Metal_k`.
        - Never let a block's counter *increase* via reconciliation unless it is a newly spawned block or explicitly edited by the user in Shuffle-Move.
     4. **Internal compatibility guard:** Helper checks exact `"Metal"` in [custom_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/custom_utils.py#L28), [custom_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/custom_utils.py#L512), and [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py#L295). Keep internal `Match.name` as `"Metal"` (or `"Barrier_Metal"`) during Tapper/masking logic, and apply the reconciled `Metal_1`–`Metal_5` names only when serializing `board.txt` in [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py#L221-L248) (plus add an `is_metal_name(name)` helper for safety).
   - **Known unavoidable edge case (documented for user):** If an enemy disruption replaces an *already existing* metal block on the exact same tile, visually it looks identical to the old block. The user can click/edit that tile back to `Metal_5` in Shuffle-Move, and because Helper queries `getBoard` before reconciling, the manual correction is preserved on all subsequent turns.

---

## Part 2: Hybrid Missing Non-Support Pokémon Detection & Disruption Hint Table

### 2.1 Stage-Disruption Hint Table (`assets/stage_disruptions.json`)
We analyzed `Pokemon_Shuffle_Guide.xlsx` (`38` tabs) against `Shuffle-Move`'s [stages_mobile.txt](file:///d:/Git/Shuffle-Move/src/main/resources/config/defaults/stages_mobile.txt) (`670` Main, `52` EX, `492` SP) and `assets/icons_processed` (`1,099` icons):

| Spreadsheet Scope | Rows | Populated Disruption Text | Gaps / Notes |
|---|---:|---:|---|
| Main (`PB`–`EF`, Stages 1–580) | 580 | **532 (91.7%)** | 48 blank (mostly 533–580, plus 506/525/530); Main 581–700 absent. **290** mention specific Pokémon disruptions, **224** barriers, **207** rocks, **200** blocks, **19** clouds. |
| EX (`EX1`–`EX48`) | 48 | **44 (91.7%)** | EX49–EX53 absent (not auto-corrected anyway when `adb_move` is OFF). |
| `SP` (Challenges / Once-a-Day) | 130 | **80 (61.5%)** | Post-mid-2017 special stages missing. |
| `DaySaf` (Daily & Safaris) | 173 | **111 (64.2%)** | Includes Daily #1–#8, Special Daily #1–#3, Safaris #1–#16. |
| `EBs` (Escalation Battles) | 349 | **243 (69.6%)** | Keyed by `(Pokemon, level_range)` (e.g., `SP 30-39`). |
| `Comp` (Competitions) | 49 | **42 (85.7%)** | Mix of Timed and Turn-based variants. |
| `Events` | 52 | **1 (1.9%)** | Mostly empty template rows. |

> [!NOTE]
> **Spreadsheet quirks discovered during inspection:**
> - Column B (`Pokemon` icon column) evaluates to `#REF!` in openpyxl because the original Google Sheet used `IMAGE()` formulas; the actual Pokémon name is in **Column C** (`r[2]`) on `EX`, `SP`, `Events`, `DaySaf`, `EBs`, `Comp` (and Main stage sheets use `stages_mobile.txt` as authoritative Pokémon name for Stage `001`–`670`!).
> - Disruptions are free-text (`Board: ... / Initial: ... / Timer: ... / Added Support: ...`) with plurals (`Mareeps`, `Nidoran M`, `Rocks`, `Blocks`, `Barriers`, `Black Clouds`, `Coins`) and form suffixes (`(Altered)`, `Alola Form`, `50%`, `Winking`).

#### Offline Parser Script (`tools/build_stage_disruptions.py`)
Create a repeatable offline builder script that parses `Pokemon_Shuffle_Guide.xlsx` + `stages_mobile.txt` + `assets/icons_processed/` into a compact, version-controlled JSON file `assets/stage_disruptions.json`:
```json
{
  "main": {
    "012": {
      "pokemon": "Mareep",
      "generic": ["_Wood"],
      "species": ["Mareep"],
      "has_barriers": false,
      "has_fifth_support": false,
      "source": "guide"
    }
  },
  "ex": { ... },
  "special": [
    {
      "stage_id": "SP_...",
      "pokemon": "Giratina",
      "form_hint": "Altered",
      "category": "eb",
      "level_min": 30,
      "level_max": 39,
      "moves": 18,
      "generic": ["_Wood"],
      "species": ["Giratina"],
      "has_barriers": true
    }
  ]
}
```
- **Parsing rules:**
  - Map keywords `rock`/`rocks` → `_Wood`, `block`/`blocks` → `_Metal`, `cloud`/`clouds` → `_Fog`, `coin`/`coins` → `_Coin`, `barrier`/`barriers`/`ice` → `has_barriers: true`.
  - Match Pokémon species names longest-first against `assets/icons_processed` stems + alias table (handling plurals, `"Nidoran M"` → `Nidoran_m`, `"Nidoran F"` → `Nidoran_f`, `"Alola"` → `*_a`, `"Winking"` → `*_w`, `"Shiny"` → `*_s`, `"Itself"` / `"the stage's Pokémon"` → current stage's Pokémon!).
  - Flag `Added Support: <X>` (5th support) cleanly so Helper knows whether `<X>` is expected on the board from turn 1.
- **Strictly a hint, never ground truth:**
  - Never add a species solely because the table lists it — it must still be **visually detected** on the board.
  - Never suppress detection if a stage is missing from the table (e.g., Main 581–700 or newer Special Stages) — simply fall back to the user confirmation path.

### 2.2 Global Catalog Index & Hybrid Decision Flow
Empirical benchmark results on Helper's real `1.tflite` MediaPipe embedder (`1,099` `icons_processed` icons):
- Precomputing the full catalog embedding matrix `(1099, 1024)` takes ~5.2s once → cached to `assets/models/catalog_embeddings.npz` (`float16`, ~2.2 MB, `<10 ms` load, `<0.1 ms` vectorized cosine lookup per cell).
- Retrieval accuracy on real in-game captures: **89.3% Top-1**, **94.6% Top-3**.
- In-team true match similarity: mean **0.776** (`p05 = 0.644`); wrong-team max similarity: mean **0.530** (`p95 = 0.629`, `max = 0.650`).

#### Hard Guard: Disable Auto-Correction When `adb_move` Is OFF
> [!IMPORTANT]
> Per user requirement, check `config_utils.config_values.get("adb_move")` **before** running any automatic team modification:
> - When `adb_move` is **OFF** (e.g., EX stages / manual suggestion-only mode): **never** auto-add Pokémon to the team or interrupt with auto-correction popups (only log a quiet diagnostic if desired). Barrier **in-memory fallback classification** (Part 3) still runs cleanly so suggestions stay accurate without mutating the team.

#### Trigger & Decision Tiers (when `adb_move` is ON and board is settled, not mid-combo, not timed stage)
Trigger an out-of-team check when **either**:
- One or more cells score below `TEAM_CONFIDENCE_THRESHOLD` (`0.63`), **OR**
- Shuffle-Move returns a settle-board / `0,0 -> 0,0` / `"Wrong Board"` anomaly on a non-empty, settled board.

For each low-confidence cell `i`:
1. Query the cached full catalog (`icons_processed`, excluding already-active team icons, using center-crop if `has_white_border` is true).
2. Require a strong visual margin over the current team's best match: `catalog_sim >= 0.72` AND `catalog_sim - team_sim >= 0.10`.
3. Check the **stage disruption hint** (resolved from `Stage` number for Main stages, or Part 4 resolver for Special Stages):
   - **Tier A — Auto-Add (No Prompt):**
     - `adb_move` is ON, **AND**
     - Stage is identified with a hint entry containing `candidate` (either in `species` or in `generic` like `_Wood`/`_Metal`/`_Coin`/`_Fog`), **AND**
     - Visual catalog match agrees (`candidate` is Top-1, or Top-3 when `catalog_sim >= 0.70` and it's the *only* hinted disruption in Top-3 — boosting effective recall from 89.3% to ~94.6% with near-zero false positives!).
     - Action: dispatch `root.insert_image_widget(candidate_filename, stage_added=True)` on the Tkinter main thread via `root.master.after(0, ...)` + `threading.Event`, mark `current_run.has_modifications = True`, log the auto-addition (e.g., `Auto-added stage disruption 'Mareep' (Stage 012 hint + visual 0.84)`), and immediately re-classify the current board before calling Shuffle-Move.
     - **Auto-enable `has_barrier` when hinted:** When `adb_move` is ON and the resolved stage hint has `has_barriers: true` while Helper's `has_barrier` switch is OFF, automatically enable `has_barrier` on the Tkinter main thread (updating the UI switch, `config_utils`, and `loaded_icons_cache`, then re-scanning the board if needed) and log the change. Never auto-toggle when `adb_move` is OFF.
   - **Tier B — User Confirmation Dialog (Fallback):**
     - Triggered when the stage is unknown/unlisted in the guide, OR the visually detected Pokémon is **not** in the stage's hint list (e.g., guide inaccuracy/outdated stage), OR visual confidence is moderate (`0.66 <= catalog_sim < 0.72`).
     - Pause the loop cleanly and show a compact modal `CTkToplevel` on the Tkinter main thread displaying:
       - The cropped board cell(s),
       - Top-3 catalog candidates (with thumbnails, names, and similarity scores),
       - Buttons: **Add as Stage-Added Support**, **Ignore for This Stage** (records in `current_run.ignored_candidates` so it won't re-prompt), and **Open Manual Icon Register**.
     - Also maintain a per-stage `session_confirmed_disruptions` cache so repeating the same stage in a farming loop never re-prompts for the same Pokémon.

---

## Part 3: Missing Barrier Icons, Purity-Gated Auto-Save, & Build Persistence

### 3.1 Always-On Center-Crop Barrier Fallback (Eliminates Missing-Barrier Infinite Loops)
Currently, `assets/icons_barrier/` only covers **178 of 1,099** icons. When `has_barrier=True` and `fake_barrier=False`, any Pokémon missing from `icons_barrier/` gets `Icon.images_list = []` → `cosine_similarity = 0`, causing it to be misread as an un-barriered tile (leading to frozen-swap or settle-board infinite loops).

Empirical findings on the full Helper dataset (`3,377` non-barrier images + `178` barrier images):
- `has_white_border` (`match_icons.py:110`, 3rd-highest of 4 border means on 5px-trimmed 128×128 cell, 10px strip):
  - At **threshold = 160**: **0 / 3,377 (0.00%)** false positives across all `icons_processed` + `icons_extra`, and **174 / 178 (97.8%)** true positive recall across `icons_barrier`!
- **Center-crop `[18:110, 18:110]`** removes the ice frame and boosts barrier species identification from **91.6% → 96.6%** (`172/178`) against a 6-icon team.

**Design:**
- Whenever `has_barriers` is active and `has_white_border(trimmed_cell, threshold=160)` is `True`:
  - If the best-matching active team icon already has real `icons_barrier` templates and scores `>= 0.72`, use it directly.
  - Otherwise (missing barrier icon for that Pokémon, or low score): embed the **center crop `[18:110, 18:110]`** and compare against precomputed center-crop embeddings of the active team's base icons (and if still `< 0.63`, against the full catalog center-crop embeddings under Part 2!).
  - Mark the cell as `Barrier_<Pokemon>` immediately so **Shuffle-Move gets the right frozen cell on the very first turn**, even before any barrier image is saved to disk!

### 3.2 Purity-Gated Auto-Saving of Barrier Images
The user wants Helper to auto-save a newly encountered barrier cell to `icons_barrier/` **only if the captured tile is "pure"** — specifically:
1. **No barrier "shine" animation** (the diagonal white/cyan specular glint sweeping over frozen tiles), AND
2. **No Pokémon idle animation** (size dilation / pulsing or rotation wobble).
Otherwise: **do NOT save**, keep using the center-crop fallback for gameplay, and **notify the user** so they can add it manually if desired.

#### Empirical Findings from Benchmarking All 178 Existing `icons_barrier` Icons
Testing the real `assets/icons_barrier` dataset against canonical `assets/icons_processed` icons revealed two crucial facts:
1. **Static padding offset (~5–10% scale):** Even static tiles like `_Metal.png` (which have no idle animation) peak at `scale = 1.10, angle = 0°` against `icons_processed/_Metal.png` because `icons_processed` has slightly wider transparent padding than raw board crops. Therefore, **single-frame scale comparison alone cannot detect idle dilation** — we need **multi-frame stability**!
2. **Shine & rotation signals are super clean:**
   - Pure barrier icons vs shine-covered duplicates in the existing dataset:
     - `Zygarde-50.png` (clean): `bright_white_excess = -0.004`, `ncc = 0.695` vs `Zygarde-50_2.png` (shining): `bright_white_excess = +0.263`, `ncc = 0.317`.
     - `_Metal.png` (clean): `bright_white_excess = 0.000`, `ncc = 0.736` vs `_Metal_1.png` (shining): `bright_white_excess = +0.278`, `ncc = 0.320`.
     - `Shaymin_1.png` (rotated + shining): best alignment at `angle = -8°`, `bright_white_excess = +0.427`!

#### Two-Stage Barrier Purity Filter (Only Triggered When a Team Pokémon Has 0 Saved Barrier Icons)
Because this only runs **once per missing barrier species** (not on every move), taking a brief verification burst adds zero steady-state overhead:

1. **Stage 1 — Multi-Frame Temporal Stability Check (catches BOTH moving shine AND idle dilation/rotation):**
   - When a cell is classified via center-crop fallback as `Barrier_<Pokemon>` and `<Pokemon>` currently has **no** saved barrier image (and hasn't already failed capture this stage):
   - Capture **2 additional ADB frames** spaced `~220 ms` apart (3 frames total spanning `~440 ms`; an idle pulse or barrier shine sweep visibly moves within `200–450 ms`) — **only while the board is idle/settled** (before executing the swipe).
   - Compare the cell's interior `[16:112, 16:112]` across `(F0, F1)` and `(F1, F2)`:
     - Compute pixel-wise mean absolute difference (`MAD`) and 95th-percentile pixel delta (`P95_diff`) on grayscale + HSV V-channel.
     - **Pure requirement:** `max(MAD_01, MAD_12) <= 2.5` AND `max(P95_01, P95_12) <= 10` (i.e., the tile is completely motionless — neither dilating/rotating nor having a shine sweep across it!).
   - *(Tip: if 2+ identical `Barrier_<Pokemon>` cells exist on the board simultaneously, evaluate all of them in the same 3-frame burst and pick the cleanest pure one!)*
2. **Stage 2 — Single-Frame Reference Sanity Checks (catches static/slow shine or constant tilt):**
   - **Specular Shine Gate:** Compare interior `[18:110, 18:110]` HSV bright-desaturated pixel fraction (`V > 235` and `S < 45`) against the canonical `icons_processed/<Pokemon>.png`:
     - Require `bright_white_excess <= 0.08` (clean icons average `~0.00–0.06`; shining icons jump to `0.20–0.43`).
   - **Rotation Gate:** Run a fast 5-angle check (`-8°, -4°, 0°, +4°, +8°` at calibrated scale `1.05`) of the cell's interior against `icons_processed/<Pokemon>.png`:
     - Require `best_angle == 0°` (or `ncc(best_angle) - ncc(0°) <= 0.03`).
   - **Identity Confidence Gate:** Require center-crop cosine similarity `>= 0.75` AND margin over 2nd-best team icon `>= 0.10`, and `has_white_border` passes with at least 3 borders `> 165`.
3. **Outcome:**
   - **All gates pass (PURE):** Save the 128×128 cell to the **persistent user barrier directory** (Section 3.3), immediately reload that single `Icon` entry in `loaded_icons_cache`, refresh the tooltip (`reveal_or_hide_barrier_img()` on UI thread), and log `Auto-saved pure barrier icon for <Pokemon>`.
   - **Any gate fails (IMPURE):** Do **not** save. Track in `current_run.pending_barrier_captures` (optionally retry on the next turn if the tile is still present — a cell that was mid-shine on turn 1 will often be motionless and pure on turn 2!). If still uncaptured after 2 attempts, log a clear warning and display a non-blocking status notification in Helper's UI telling the user `<Pokemon> barrier icon could not be captured cleanly — please add manually via Register Icon`.

### 3.3 Persistent User Assets Directory (Survives `build.ps1` Rebuilds)
Currently [build.ps1](file:///d:/Git/Shuffle-Move-Helper/build.ps1#L13-L35) copies `assets\*` into `dist\main\assets` and zips `dist\main\*`. Unzipping a new build over the deployment folder resets `assets/icons_barrier/` and `assets/icons_extra/`, wiping user-added images.

**Fix:**
- Define a persistent user data directory outside the unzipped application folder in [constants.py](file:///d:/Git/Shuffle-Move-Helper/app/src/constants.py):
  - `USER_ASSETS_PATH = Path.home() / "Shuffle-Move-Helper" / "assets"` (confirmed default, right alongside `~/Shuffle-Move/`, optionally overridable via `config.ini`), containing `icons_barrier/`, `icons_extra/`, and `learned_stage_disruptions.json`.
- Update [classes.py](file:///d:/Git/Shuffle-Move-Helper/app/src/classes.py#L64-L79) (`Icon.populate_images`) and [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py#L773-L795) (`insert_extra_images_tooltip`) to **read from both** bundled `assets/` AND `USER_ASSETS_PATH` (deduplicated).
- Update [icon_register.py](file:///d:/Git/Shuffle-Move-Helper/app/src/icon_register.py#L149-L158) (`save_new_icon`) and auto-captured barrier saving to **write to `USER_ASSETS_PATH`** by default (with optional "Export to repo assets" button or helper if desired).
- Result: Running `build.ps1` and unzipping a new release **never** erases manually registered or auto-captured icons!

---

## Part 4: Special Stage Detection — Feasibility Investigation & Design

### 4.1 What Is Already on Screen & Already in the Codebase
Inspecting [constants.py](file:///d:/Git/Shuffle-Move-Helper/app/src/constants.py#L78-L221), [adb_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/adb_utils.py#L530-L591), [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py#L195-L214), and [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py#L120-L148) reveals that Helper **already has half the plumbing built**:
1. **Opponent Pokémon Name (`StageName`)** — Positioned right above the top-right corner of the board on **every** stage (Main, EX, Escalation, Safari, Daily, Special).
   - `adb_utils.get_current_stage_name(img)` already OCRs `"StageName"` (used today for Survival Mode, `RANDOM`, and Escalation Battles!).
   - Bounding box exists for `1600x900`, `1080x2342`, and `2076x2152` (missing only on `1440x3120` and `1080x2160`, where it can be added or derived proportionally from `"Board"`).
2. **Stage Header (`Stage`)** — Top-left box (`adb_utils.get_current_stage_number(img)`):
   - Main stages: numeric (`001`–`700`).
   - EX stages: `EX1`–`EX53` (or `EX 12`).
   - Escalation Battles: numeric level (`1`–`500`, e.g., `Lv. 50`, with `escalation_battle` toggle).
   - Special stages (Great/Ultra/High-Speed/Daily/Safari/Once-a-Day/Competitions): displays `"SP"` / `"Special"` / blank (non-numeric).
3. **Moves / Time Left (`MovesLeft`)** — Already OCR'd on every scan (`adb_utils.get_moves_left(img)`), which on turn 1 (`first_move == True`) gives the stage's **starting move count or timer**!
4. **Stage Database (`stages_mobile.txt`)** — Contains **492 `SP_*` stages** (`STAGE SP_xxx <PokemonName> <Type> <StartingMoves> <HP>`).

### 4.2 Quantitative Feasibility Findings

We cross-referenced all 492 `SP_*` stages in `stages_mobile.txt` against `Pokemon_Shuffle_Guide.xlsx` (`SP`, `Events`, `DaySaf`, `EBs`, `Comp`):

| Dimension | Measured Data | Feasibility Verdict |
|---|---|---|
| **1. Detecting that a stage IS a Special Stage** | `Stage` box is non-numeric (`SP`/blank) while `is_on_stage` is true (or `escalation_battle` is on) | **Very High (~98%)** |
| **2. Identifying the Opponent Pokémon Name** | `StageName` OCR + fuzzy match against `stages_mobile.txt` (already proven in Survival Mode & EBs). Note: 36 base Pokémon names have multiple form variants (e.g., Pikachu hats/winking, Alolan forms, Zygarde 10%/50%/Complete, Giratina Altered/Origin, Rotom forms, Shaymin Land/Sky) whose display text may omit the form suffix. | **High (~85–90%)** for base species; **Medium (~65%)** when distinguishing form variants from text alone |
| **3. Disambiguating Exact `SP_*` Stage ID** | Out of `457` unique Pokémon names in `stages_mobile.txt`'s `492` SP entries: **434 (95.0%)** map to a **single unique SP stage**. Adding `starting_moves` (captured on move 1) narrows collisions down to just **9 `(name, moves)` pairs** across all 492 SP stages (mostly starter 5-move events, Delibird Holiday, Mewtwo 16-move, Mew 20-move). | **High (~90%+)** when `(StageName, starting_moves, timed_vs_moves, escalation_level)` are combined |
| **4. Resolving Disruption Hints from `Pokemon_Shuffle_Guide.xlsx`** | Only **368 / 492 (74.8%)** of `stages_mobile.txt` SP entries exist in the spreadsheet, and only **234 / 492 (47.6%)** have populated disruption text. Furthermore, the spreadsheet dates from ~mid-2017 (missing newer Alola/late-2017–2018 special stages and post-2018 24-week rotation reruns whose disruptions sometimes changed). | **Medium / Partial (~48% coverage)** from this spreadsheet alone |
| **5. Fixing Current `load_stages_dict()` Bug** | [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py#L139-L148) currently stores only the **first** occurrence of each Pokémon name (`if key not in stage_dict`), so Main stages shadow SP stages (e.g., `Mewtwo` resolves to Main/EX instead of `SP_158*`). | **Trivial fix** (index by `(category, name)` + list of candidates) |

### 4.3 Can We Also Detect Opponent Form Visually (Portrait / TopScreen)?
- In Pokémon Shuffle Mobile, the opponent Pokémon's **3D-style icon/portrait** is rendered in the upper-right of `TopScreen` (just above `StageName`), and its **type badge** sits beside it.
- **Challenge:** The top-screen opponent sprite is rendered with a different scale, shadow, animated bobbing, and battle background (plus HP bar overlap / drop gifts) compared to the flat 128×128 tile icons in `assets/icons_processed/`. Matching it directly against `icons_processed` with the tile embedder would be noticeably noisier (~60–75%) and resolution-dependent (requires calibrating a new `OpponentSprite` crop box for every device resolution).
- **Better signal already on the board:** On form-variant stages (e.g., Rotom forms, Winking Pikachu, Alolan forms, Zygarde forms), the disruption itself is almost always that exact form's **tile icon on the 6×6 board** — which our Part 2 full-catalog tile embedder ALREADY identifies directly at ~89% Top-1 / ~95% Top-3!
- **Therefore:** If `StageName` OCR matches a base name with multiple forms (e.g., `"Pikachu"` or `"Giratina"`), we can union the disruption hints of the matching `(base_name, moves)` candidates (or narrow by Escalation level for EBs) and let the **board tile embedder** pick the exact form!

### 4.4 Feasibility Verdict & Recommended Phased Design
> [!TIP]
> **Verdict: Worth implementing as a lightweight, best-effort Stage Resolver (High ROI, low risk), NOT a heavy vision pipeline.**
> Because the disruption table is strictly a **hint** (never blocking visual fallback):
> - Identifying the stage via `(Stage header, StageName OCR, turn-1 MovesLeft / Timed flag, Escalation Level)` reuses existing OCR boxes and takes **<50 ms** once per stage entry.
> - When a Special Stage *is* covered in the hint table (~48% of `SP_*` stages, plus most Escalation Battles and Safaris/Dailies), Helper gets automatic confirmation just like Main stages!
> - When a Special Stage is *not* in the hint table (or ambiguous across multiple forms), Helper cleanly falls back to **Tier B (one-time user confirmation)** and caches the confirmed disruption in a **per-session / persistent user stage-disruption cache** (`USER_ASSETS_PATH/learned_stage_disruptions.json`) keyed by `(stage_category, stage_name, starting_moves)` — so **after confirming once on run #1 of a farming session, runs #2–#100 auto-confirm with 100% accuracy**, even for stages missing from the 2017 guide!

#### Proposed Special Stage Resolver (`app/src/stage_resolver.py`)
1. **Run once on stage start** (when `current_run.first_move == True`, or once per stage if OCR failed on frame 1 — never re-OCR every turn):
   - Read `raw_stage = adb_utils.get_current_stage_number(img)` (top-left `"Stage"` box).
   - Read `raw_name = adb_utils.get_current_stage_name(img)` (right `"StageName"` box; skip gracefully if box undefined for current resolution).
   - Read `initial_moves = adb_utils.get_moves_left(img)` and `is_timed = (":" in raw_moves)`.
2. **Classify Stage Category:**
   - **Escalation Battle:** `adb_utils.is_escalation_battle()` is True → category `"eb"`, `level = parse_int(raw_stage)`, match `(raw_name, level)` against `EBs` level ranges (`level_min <= level <= level_max`).
   - **EX Stage:** `raw_stage` starts with `"EX"` (or `is_timed` and matches `EX` table) → category `"ex"`.
   - **Main Stage:** `raw_stage` is numeric (`1..700`) and not EB → category `"main"`, key `"{:03d}"`. Cross-check `raw_name` against `stages_mobile.txt` when available to guard against OCR misreads (e.g., `108` read as `188`).
   - **Special Stage:** `raw_stage` is empty / `"SP"` / non-numeric → category `"special"`. Match `(fuzzy(raw_name), initial_moves, is_timed)` against `stages_mobile.txt` `SP_*` entries AND `stage_disruptions.json["special"]`.
     - If multiple forms share `raw_name` + `initial_moves`, return the **union** of their hint species (marked `ambiguous=True` so auto-add requires higher visual confidence `>= 0.78`, otherwise prompts once and caches).
3. **Self-Learning Local Override Cache (`USER_ASSETS_PATH/learned_stage_disruptions.json`):**
   - Whenever the user confirms (via Tier B dialog) adding a stage-added Pokémon on any Main or Special stage, record `(stage_key -> species)` locally so future runs of that stage (including post-2017 Special Stages and Main 581–700!) auto-confirm immediately.
   - *(Optional future enhancement)* Add `StageName` coordinates for `1440x3120` and `1080x2160` in `constants.py` (or fallback proportional box derived from `Board`).

---

## Ordered Implementation Roadmap

### Phase 1 — Shuffle-Move (Java): Quiet Move Execution & Live Board Query *(Completed)*
- **Files:**
  - [ShuffleController.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleController.java)
  - [ShuffleModel.java](file:///d:/Git/Shuffle-Move/src/main/java/shuffle/fwk/ShuffleModel.java)
  - [MetalCountdownSocketTest.java](file:///d:/Git/Shuffle-Move/src/test/java/shuffle/test/fwk/MetalCountdownSocketTest.java)
- **Completed Changes:**
  1. Fixed `loadNewBoard` hang when `loadAll()` returns `false` via `loadAllForSocket()` + 45s timeout guard.
  2. Added `ShuffleModel.doSelectedMoveQuiet(List<Integer>)` and `ShuffleController.doSelectedMoveQuiet(...)` (EDT-safe, updates board + `undoStack` + moves/score + repaint, no `toFront()`, no `setDataChanged()`).
  3. Added `serializeBoard()` and socket commands `applyMove <r1>,<c1> -> <r2>,<c2>`, `getBoard`, and `getAllResults` in `handleSocketCommand()`.

### Phase 2 — Helper (Python): Metal Countdown Reconciliation *(Completed)*
- **Files:**
  - [metal_tracker.py](file:///d:/Git/Shuffle-Move-Helper/app/src/metal_tracker.py) & [test_metal_tracker.py](file:///d:/Git/Shuffle-Move-Helper/tests/test_metal_tracker.py)
  - [socket_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/socket_utils.py), [execution_variables.py](file:///d:/Git/Shuffle-Move-Helper/app/src/execution_variables.py), [classes.py](file:///d:/Git/Shuffle-Move-Helper/app/src/classes.py), [custom_utils.py](file:///d:/Git/Shuffle-Move-Helper/app/src/custom_utils.py), [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py), [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py), [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py)
- **Completed Changes:**
  1. Added `send_command()`, `apply_move()`, and `get_board()` socket clients.
  2. Tracked `pending_move`, `pre_move_moves_left`, `pre_move_board`, `last_written_board`, `last_scan_moves_left`, and `tapper_used_last_turn` in `ExecutionVariable`, preserving metal tracking across F2 manual execution (`keep_id=True`) and loop-off transitions (`keep_metal=True`).
  3. Implemented column-wise bottom-to-top DP metal reconciliation, manual-edit detection, cold-start live-board adoption, new-stage reset detection, and unreadable-moves fallback in `metal_tracker.py`.
  4. Applied reconciled `Metal_1`–`Metal_4`/`Metal` names at `board.txt` serialization while preserving internal `"Metal"` compatibility for Tapper/masking.

### Phase 3 — Helper (Python): Persistent User Assets, Barrier Fallback, & Purity-Gated Auto-Save *(Pending)*
- **Files:**
  - [constants.py](file:///d:/Git/Shuffle-Move-Helper/app/src/constants.py) (`USER_ASSETS_PATH` + `USER_IMAGES_BARRIER_PATH` / `USER_IMAGES_EXTRA_PATH`)
  - [classes.py](file:///d:/Git/Shuffle-Move-Helper/app/src/classes.py) (`Icon.populate_images` reads bundled + user assets)
  - [icon_register.py](file:///d:/Git/Shuffle-Move-Helper/app/src/icon_register.py) (`save_new_icon` writes to user assets)
  - New module `app/src/barrier_utils.py` (center-crop fallback + 2-stage purity filter: 3-frame temporal stability + HSV specular shine gate + rotation gate)
  - [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py) & [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py) (integrate fallback, purity capture, tooltip refresh, non-blocking impure notification)
- **Changes:**
  1. Add persistent user-assets overlay outside unzipped `dist/` folder.
  2. Lower `has_white_border` threshold from `170` → `160` (0.00% FP, 97.8% TP) and run center-crop `[18:110, 18:110]` fallback whenever a barriered tile lacks a matching real barrier template.
  3. On missing barrier species, run 3-frame stability + shine + rotation purity check; auto-save if pure, notify user if impure after 2 attempts.

### Phase 4 — Helper (Python): Stage Disruption Hint Table, Special Stage Resolver, & Hybrid Auto-Team Correction *(Pending)*
- **Files:**
  - New build-time script `tools/build_stage_disruptions.py` → generates `assets/stage_disruptions.json` (and `tools/build_catalog_embeddings.py` or lazy cache for `catalog_embeddings.npz`)
  - New module `app/src/stage_resolver.py` (Main / EX / EB / Special Stage identification + `learned_stage_disruptions.json` cache)
  - New module `app/src/team_auto_correct.py` (catalog search, Tier A auto-add, Tier B confirmation dialog)
  - [shuffle_config_files.py](file:///d:/Git/Shuffle-Move-Helper/app/src/shuffle_config_files.py) (fix multi-stage collision in `load_stages_dict()`)
  - [match_icons.py](file:///d:/Git/Shuffle-Move-Helper/app/src/match_icons.py) & [main.py](file:///d:/Git/Shuffle-Move-Helper/app/main.py) (wire resolver, auto-enabling `has_barrier` when hinted, and hybrid correction with **strict `adb_move == True` guard** and thread-safe UI dispatch)
  - [build.ps1](file:///d:/Git/Shuffle-Move-Helper/build.ps1) (verify `stage_disruptions.json` is included in `assets\*` copy — automatic since `Copy-Item assets\*` is recursive)

---

## Verification Plan

1. **Shuffle-Move (Java):**
   - *[Done]* `MetalCountdownSocketTest`, `BoardTest`, and `SimulationTaskTest` pass via `JUnitCore` (12/12 OK) verifying `doSelectedMoveQuiet` decrements `Metal` → `Metal_4` → … → `Metal_1` → gravity/erasure, preserves undo stack, skips re-simulation, avoids `loadNewBoard` hangs on unchanged files, and handles `getBoard` + `applyMove`.
2. **Helper Unit Tests (Python — `C:\Python311\python.exe -m unittest discover -s tests -v`):**
   - *[Done]* `test_metal_tracker.py` (18 tests: exact stay, gravity drop, disruption spawn, Block Smash, mixed vanish/spawn, barrier prefix, Tapper degradation, manual edits, rejected swipe, cold-start adoption, manual execution/F2, new-stage reset), plus `test_board_settle.py` and `test_audio_settle.py`.
   - `barrier_utils.py`: test purity filter against known clean (`Zygarde-50.png`, `_Metal.png`) vs known shine/rotated (`Zygarde-50_2.png`, `_Metal_1.png`, `Shaymin_1.png`) images from `assets/icons_barrier`, plus synthetic multi-frame motion/shine injection.
   - `build_stage_disruptions.py` & `stage_resolver.py`: verify Main 1–580 parsing accuracy on spot-checked stages, EB level-range lookup, Special Stage `(StageName, moves)` disambiguation, and `learned_stage_disruptions.json` persistence.
   - `team_auto_correct.py`: verify **`adb_move=False` strictly disables all auto-add, prompts, and `has_barrier` auto-toggling**; verify Tier A auto-adds only when visual + hint agree; verify `has_barrier` auto-enables when hinted and `adb_move=True`; verify Tier B prompts and respects "Ignore for This Stage".
3. **End-to-End Smoke Tests:**
   - Run `build.ps1`, unzip to a test directory, confirm user-captured icons in `~/Shuffle-Move-Helper/assets/` survive rebuild/unzip.
   - Live ADB + Shuffle-Move test on: (a) a metal-heavy Main stage (verify countdowns decrement 5→4→3→2→1→Air and manual edit sticks), (b) a Main stage with an unlisted Pokémon disruption (verify auto-add via hint table), (c) a barrier stage missing a team Pokémon's barrier icon (verify pure auto-save vs impure notification), (d) an EX stage with `adb_move=False` (verify zero automatic team changes), and (e) a Special Stage / Escalation Battle (verify `StageName` + moves resolution and learned-cache reuse).

---

## Re-Plan If

- Shuffle-Move's Swing EDT locking around `doSelectedMoveQuiet` deadlocks with `SimulationCore`'s worker thread during socket handling.
- In-game ADB screenshot latency for the 3-frame barrier purity burst exceeds ~1.5s total (in which case switch to **cross-turn temporal comparison** — comparing the same stationary barrier cell across consecutive turns instead of an intra-turn 3-frame burst).
- OCR on `StageName` proves unreliable on a specific device resolution (e.g., high failure rate on dark/light backgrounds without thresholding/upscaling).
- `Pokemon_Shuffle_Guide.xlsx` free-text disruption parsing produces too many false species matches (e.g., generic English words colliding with Pokémon names like `Onix`/`Ditto`/`Muk` — mitigate via strict capitalization/context patterns or review parser report before committing `stage_disruptions.json`).

---

## Confirmed Design Decisions

1. **Persistent User Assets location:** Confirmed — use `~/Shuffle-Move-Helper/assets/` (right alongside `~/Shuffle-Move/`) for auto-captured/manually registered `icons_barrier/` & `icons_extra/` and `learned_stage_disruptions.json`, so `build.ps1` + unzip never wipes user assets.
2. **Barrier purity check:** Confirmed — use the 3-frame ADB burst (2 extra screenshots spaced `~220 ms` apart, once per missing barrier species) combined with the HSV specular shine gate and rotation gate.
3. **Auto-enabling `has_barrier`:** Confirmed — automatically enable the `has_barrier` toggle on the UI thread when `adb_move` is ON and the stage hint indicates `has_barriers: true` (never auto-toggle when `adb_move` is OFF).
