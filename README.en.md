# AquaDungeon C - Explore C Programs with Aquatan

[日本語](README.md) | English

An RPG that turns a C program into a dungeon map and lets you step through the program's real execution.\
Functions are rooms, conditions, loops, returns and expressions are characters to talk to, and variables are items taken out of treasure boxes.\
Each action of the player is checked against the state of the program running on LLDB, and a wrong action damages the player.

![Stage select screen](README_imgs/stage_select_en.png)

## Contents

- [How to play (download version)](#how-to-play-download-version)
- [How to run this system (for developers)](#how-to-run-this-system-for-developers)
- [How to play this game](#how-to-play-this-game)
- [Development history](#development-history)
- [Tips for developing this system](#tips-for-developing-this-system)
- [Acknowledgment](#acknowledgment)

## How to play (download version)

Download the latest `AquaDungeonC-<version>-macos-arm64.zip` from the [Releases page](https://github.com/gakkungithub/rpg-aquatan-C/releases/latest).

| Item | Details |
|---|---|
| Supported environment | Mac with Apple Silicon |
| Requirement | Xcode Command Line Tools (run `xcode-select --install` once in Terminal) |
| Records and game data | `~/Library/Application Support/CProgrammingDungeon/` |

1. Unzip it and open "AquaDungeon C.app".
2. The app is not signed, so macOS blocks it the first time.\
   Open "System Settings > Privacy & Security" and click "Open Anyway".
3. When you enter a stage for the first time, macOS may ask for permission to debug (developer tools).

On Windows (x64), extract the distributed zip file `AquaDungeonC-<version>-windows-x64.zip` and open `AquaDungeonC.bat`. See [INSTALL.en.md](INSTALL.en.md#the-distributed-version-for-windows-dedicated-wsl-environment) for the requirements and for how to update, export the records and delete the game.

## How to run this system (for developers)

This system runs on macOS (Apple Silicon) with [Homebrew](https://brew.sh/) and Xcode Command Line Tools (`xcode-select --install`).\
After cloning the repository, run the setup script once at the repository root, then start the game.\
See [INSTALL.en.md](INSTALL.en.md) for details.

```bash
./scripts/setup_mac.sh
.venv/bin/python simple.py
```

- `mapdata/` contains the C source code of each stage (the setup script copies it from `mapdata_for_distribute/`).
- When you choose a stage, the system generates a map from its source code and draws the dungeon.
- To run it from the repository on Windows, use Docker Desktop and start the game with `.\scripts\run_docker_windows.bat`. See [INSTALL.en.md](INSTALL.en.md#running-on-windows-docker) for the steps and troubleshooting.

## How to play this game

### Choosing a stage

On the stage select screen, you can choose the following.

| Item | Details |
|---|---|
| Stage | 1 to 5 (variables, conditions and functions, loops, arrays and structs, pointers). Start with the tutorial (the green button on the left) if it is your first time |
| Input mode | Keyboard & Mouse (the button with a computer, or the K key) / Touch Panel (the button with a finger on a screen, or the T key) |
| Level | 1 to 3. A higher level has less HP, MP and RP, and more failed skips and decoy treasure boxes |
| Language and color | Switch between Japanese and English (the button with a globe), Color Support (the button with an eye mark; when on, the other buttons change to colors that are easier to tell apart, and the minimap, the function list and so on can be told apart by shapes and marks as well as colors) |

Each stage button shows your record at the selected level.

- Number of ★: the ratio of HP left when you cleared the stage (0 to 5)
- Gold medal: cleared with a full score
- Shield with a crossed-out shell (MP): cleared without using MP

### Goal

Move the character with a blue hat, talk to characters and open treasure boxes in the order the program runs, and reach the goal character to clear the stage.\
The game is over when your HP reaches 0.

<img src="guide_imgs/goal.png" alt="Goal character" width="200">

### Controls

Press the **p key** (the Pause button on a touch panel) during the game to see the illustrated guide on the pause screen.

| Action | Keyboard & Mouse | Touch Panel |
|---|---|---|
| Move | Arrow keys / WASD keys | Arrow buttons |
| Dash | Keep holding a move key | Keep holding an arrow button |
| Action to forward (open a door, talk to a character) | space / Enter / z key | Forward button |
| Action on foot (open a treasure box, get into a warp zone) | f key | Foot button |
| Show the commands | c key | Command button |
| Hint | m key / shell button in the status window | Shell button in the status window |
| Rollback | r key / swirl button in the status window | Swirl button in the status window |
| Pause | p key | Pause button |
| Quit the game | Quit game button on the pause screen / × button of the window | Quit game button on the pause screen / × button of the window |

| | |
|---|---|
| <img src="guide_imgs/move.png" alt="Move" width="300"> | <img src="guide_imgs/dash.png" alt="Dash" width="300"> |

### Program and dungeon

| Program | Dungeon | What to do |
|---|---|---|
| Function | Room | Calling it moves you to its room. Talking to the return character brings you back to the caller |
| Condition (if, switch, loop condition) | Character | Open the door and talk to the condition character. A wrong condition damages you |
| Branch of a condition | Warp zone (well) | Get into the warp zone of the matching condition |
| Expression | White character | Talk to it when the next step is the expression. A variable quiz may ask whether the value of a variable has changed (a wrong answer damages you) |
| Variable | Treasure box | Open them in the order of declaration to get the items (variables) |
| Standard input (scanf, etc.) | stdin command | When the program waits for input, type values like `3 2` |

| | |
|---|---|
| <img src="guide_imgs/door.png" alt="Open a door" width="300"> | <img src="guide_imgs/characheckcondition.png" alt="Condition character" width="300"> |
| <img src="guide_imgs/item_open.png" alt="Open a treasure box" width="300"> | <img src="guide_imgs/warp.png" alt="Warp zone" width="300"> |

When you enter a function or a loop, you are asked whether to skip it.\
At level 2 or higher, a skip may fail (the warp device breaks), and then you go through it by yourself.\
Finishing a function or one iteration of a loop by yourself recovers your HP.

### Screen

<img src="guide_imgs/status.png" alt="Game screen" width="600">

| Window | Contents |
|---|---|
| Status (top left) | Stage, current function (pin), HP (heart), MP (shell, push it for a hint), RP (swirl, push it to roll back) |
| Controls | Controls available now |
| Log | Record of your actions |
| Items (top right) | Variables you got and their values. For a pointer, you can also see the values it points to |
| Source code (bottom right) | The program and the line running now |
| Minimap | The whole dungeon and the direction of the hint target |

You can scroll in windows by dragging or with the wheel (by sliding a finger on a touch panel), and click buttons or "▶" to see more details.

### Hint, rollback and commands

| Feature | Details |
|---|---|
| Hint | Spend 1 MP to get a hint of the next action. The target character or treasure box blinks, and the arrow on the minimap shows its direction |
| Rollback | Spend 1 RP to go back to just before the chosen line. It recovers half of the HP lost by mistakes since that line |
| stdin | Type values when the program waits for input |

| | |
|---|---|
| <img src="guide_imgs/hint_keyboard.png" alt="Hint" width="400"> | <img src="guide_imgs/rollback_keyboard.png" alt="Rollback" width="400"> |
| <img src="guide_imgs/command_window_on_keyboard.png" alt="Commands" width="400"> | <img src="guide_imgs/stdin.png" alt="Standard input" width="400"> |

## Development history

### Tags and releases

| Tag | Details |
|---|---|
| `v2025-11-09` | Version as of November 9, 2025 |
| `v2026-03-09-conference` | Version for the conference presentation in July 2026 (as of March 9, 2026) |
| `v2026-11-01-before-handler-class` | Version before the expression analysis was organized into classes (see below) |
| `v0.1.0` and later | Distributed app ([Releases](https://github.com/gakkungithub/rpg-aquatan-C/releases)) |

### December 26, 2025

![Game screen as of December 26, 2025](README_imgs/current_game_image_12_26_2025.png)

- The minimap window and the source code window can be shown at the same time.
- Added a window for controls and a log window that shows your past actions.
- Opening the command window and searching on foot can be done not only with keys but also with buttons at the bottom left of the screen.

### January 29, 2026

![Game screen as of January 29, 2026](README_imgs/current_game_image_1_29_2026.png)

- Each window shows its role at its top left, so that the role of each window is clear.
- The controls and log windows can be scrolled like the other windows.

### February 8, 2026

| | |
|---|---|
| ![Title screen in English mode](README_imgs/english_mode_title.png) | ![Game screen in English mode](README_imgs/english_mode_game.png) |

- You can switch to the English mode.

### November 1, 2026 (`v2026-11-01-before-handler-class`)

The system just before the expression analysis was organized into classes.

- There were five stages, 101 to 105 (variable declaration and calculation, conditions and functions, loops, arrays and structs, pointers), and the game was run from source (`Pipfile`).
- Talking to an expression character started a variable quiz asking whether the value of a variable had changed.
- Dynamic analysis of expressions was made, and the explanation of an expression could be seen from the red button on a character's description window.
- Scrollable windows got scroll bar knobs.
- Commands were not chosen from a list but typed in the command window, such as `rollback`, `stdin`, `goto`, `jump` and `up`.
- Hints (MP), rollback points (RP), levels, the touch panel mode and the distributed app were added after this.

### December 26, 2026 (`v0.3.1`)

This version made the November 1 system much easier to play and available on more platforms. The images show the screens at that time.

| Stage select screen with levels and input modes | Hint that shows the next action |
|---|---|
| ![Stage select screen in v0.3.1](README_imgs/v0.3.1_stage_select_en.png) | ![Hint in v0.3.1](README_imgs/v0.3.1_hint_keyboard.png) |
| **Rollback using RP** | **Touch panel controls and the command list** |
| ![Rollback in v0.3.1](README_imgs/v0.3.1_rollback_keyboard.png) | ![Touch panel controls in v0.3.1](README_imgs/v0.3.1_command_window_on_touch.png) |

| Area | Main updates since November 1 |
|---|---|
| Analysis | Organized the expression analysis into classes, and supported expressions with side effects such as `i++`, standard library functions, `void` functions and variable declarations in `for` statements. |
| Help | Added hints, which use MP to show the next action. Rollbacks now use RP and restore half of the HP lost by mistakes. |
| Difficulty | Added levels 1 to 3. At levels 2 and 3, skipping can fail and decoy treasure boxes appear. Going through a function or loop by yourself recovers HP. |
| Controls | You can choose keyboard and mouse or touch panel. WASD keys, dashing by holding a key and scrolling with the wheel are also available. |
| Screens | Commands are chosen from a list. Added a list of the values a pointer points to, and a guide that leads first-time players to the tutorial. |
| Records | The stage select screen shows, for each level, a medal for a perfect score and a badge for clearing without MP. |
| Platforms | Renamed the game to "AquaDungeon C", and made it available as a macOS app (from `v0.1.0`) and a Windows version (from `v0.3.0`). |
| Stability | Errors in the C program or the debugging system no longer stop the game. It shows the error and returns to the stage select screen. |

## Tips for developing this system

### Structure

| Component | Location | Role |
|---|---|---|
| Map generator | `mapdata_generator/` | Parses the C AST and generates the map and events |
| Game | `simple.py` | Screens and controls with pygame |
| LLDB server | `debugger-C/c-backdoor.py` | Runs the program and judges the player's actions |
| Shared type definitions | `rpg_aquatan_utils/types/` | The shape of the JSON exchanged among the three |

### How to develop

- **With Claude Code**: [CLAUDE.md](CLAUDE.md) at the repository root describes the architecture, how each feature works and the constraints to keep.\
  Claude Code reads it at the start of its work, so update CLAUDE.md together when you add or change a feature (it is written in Japanese).\
  For a large change, it is safer to have Claude explain the plan before implementing it.
- **C source of the stages**: `mapdata/` is a working copy not tracked by git. Change the stages in `mapdata_for_distribute/`.
- **Python version**: The LLDB server and the shared type definitions run on Python 3.9 in the distributed app, so keep them runnable on 3.9 ([INSTALL.en.md](INSTALL.en.md#settings-of-the-lldb-server)).
- **Secrets**: `.local_env` and `.venv/` are specific to your Mac. Do not put credentials or other secrets in the repository.

### Branches, pull requests and tags

| Task | How |
|---|---|
| Developing a feature | Create a working branch from `main`, review it in a pull request, then merge it into `main` |
| History | Do not use `git push --force` or `git reset --hard` on published branches |
| Recording a milestone | Create an annotated tag with `git tag -a <tag> -m "<description>"` and push it with `git push origin <tag>` (`git tag -n` lists the descriptions) |
| Releasing the app | Build the zip with `APP_VERSION=<version> ./scripts/build_app.sh` and publish it with `gh release create v<version> dist/AquaDungeonC-<version>-macos-arm64.zip` |

## Acknowledgment

### Images

We use the map tile images of **[Pipoya](https://pipoya.net/)**.

### Sound effects (SE)

| Site | Terms |
|---|---|
| [OtoLogic](https://otologic.jp/) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Free for both non-commercial and commercial use, with no need to contact them. The credit "OtoLogic" is required ([terms](https://otologic.jp/free/license.html)) |
| [otosozai.com](https://otosozai.com/) | Free for personal and commercial use. For commercial use, contact them through the [mail form](https://otosozai.com/form.html). Redistributing or reselling the sounds and editing them are prohibited. If the sounds are included in a distributed program, the author's name must be shown ([rules](https://otosozai.com/rules.html)) |

Sound effects: OtoLogic (CC BY 4.0), otosozai.com
