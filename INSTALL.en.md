# Setting up the development environment (macOS)

[日本語](INSTALL.md) | English

## Requirements

- A Mac with Apple Silicon
- Xcode Command Line Tools: `xcode-select --install` (needed to compile C programs and for LLDB's debugserver)
- [Homebrew](https://brew.sh/)

## Steps

```bash
git clone git@github.com:gakkungithub/rpg-aquatan-C.git
cd rpg-aquatan-C
./scripts/setup_mac.sh
.venv/bin/python simple.py
```

`scripts/setup_mac.sh` can be run any number of times, and does the following.

1. Installs the tools in `Brewfile` (`python@3.13`, `graphviz`, `clang-format`, `llvm@20`) with `brew bundle`
2. Creates `.venv` and installs the Python packages in `requirements.txt`
3. Copies `mapdata_for_distribute/` to `mapdata/` if `mapdata/` does not exist (stages are read and written in `mapdata/`)
4. Finds the location of the LLDB Python module of `llvm@20` and the matching Python, and writes them to `.local_env`

`.local_env` and `.venv/` are specific to the Mac, so they are not tracked by git.

## Settings of the LLDB server

The game starts the LLDB server (`debugger-C/c-backdoor.py`) with a separate Python.
The LLDB Python module only works with the Python version it was built for, so it is configured apart from the game itself.
The settings are chosen in the following order.

1. The environment variables `LLDB_PYTHON` (the Python that runs the server) and `LLDB_PYTHONPATH` (the directory printed by `lldb -P`)
2. The items of the same names in `.local_env`
3. If neither is set, `/opt/homebrew/opt/python@3.13/bin/python3.13` and the bundled `debugger-C/lldb/`, as before (this depends on Homebrew's `llvm` 20.1.3, so it does not work in new environments)

The distributed app runs the server with the LLDB of Xcode Command Line Tools (`xcrun lldb -P`) and `/usr/bin/python3` (Python 3.9).
Therefore, **keep the LLDB server (`debugger-C/c-backdoor.py`) and the shared type definitions (`rpg_aquatan_utils/types/`) runnable on Python 3.9**.
For example, do not use the same quotes as the outer ones inside an f-string, do not use the `type` and `match` statements, use `X | Y` only in annotations of files with `from __future__ import annotations`, and import `NotRequired` inside `TYPE_CHECKING`.
You can check the syntax with the following commands.

```bash
/usr/bin/python3 -c "import ast; ast.parse(open('debugger-C/c-backdoor.py').read())"
/usr/bin/python3 -c "import rpg_aquatan_utils.types.json_data_type, rpg_aquatan_utils.types.map_data_generator"
```

## Building the distributed app

```bash
APP_VERSION=0.1.0 ./scripts/build_app.sh
```

`scripts/build_app.sh` does the following and creates `dist/AquaDungeonC-<version>-macos-arm64.zip` (run it on a Mac with Apple Silicon).

1. Installs `requirements-build.txt` (PyInstaller) into `.venv`
2. With `scripts/prebuild_maps.py`, formats and parses the C source of each stage on the stage select screen (`code_names` in `simple.py`) in both Japanese and English, and saves the formatted C source, `<stage>.dot` and the parse result `<stage>_parsed.pickle` in `build/prebuilt_mapdata/<ja|en>/` (`c-flowchart.py --parse-only`; the tutorial's generated map data is copied to `fixed/`)
3. Adds the margin of macOS icons to `data/app_icon.png` (a square PNG of 1024×1024 or larger) with `app_icon.py`, shrinks it to each size with `sips`, and creates the app icon `build/AppIcon.icns` with `iconutil`. To change the icon, replace this PNG (it is also used, processed in the same way, for the game window and the Dock while the game runs). The PNG is one of the following
   - Art with a transparent background: the corners are not rounded, and the non-transparent part is fitted inside the margin keeping its aspect ratio. In the built app, macOS 26 may show an icon that is not a rounded square inside a gray frame
   - An opaque square drawn to the corners: the corners are rounded. Do not round the corners yourself, and keep important parts such as characters out of about 100px (for 1024px) from each corner, since the rounded corners cut them
4. Creates `dist/AquaDungeon C.app` with `packaging/CProgrammingDungeon.spec` (ad-hoc signed). The layout stage of the map generator (`generate_bit_map.py`, numpy, pydot, python-astar) is included, while the parsing stage (`parse.py`, libclang, graphviz), matplotlib and `debugger-C/lldb/` are not

The app differs from development in the following points (see `app_paths.py` and `simple.py`).

- Data to write (`mapdata/`, `achievement.json`, `foot_print.csv` and the debuggee's working folder `work/`) is placed in `~/Library/Application Support/CProgrammingDungeon/`
- C parsing is done at build time; at play time, only the room layout (`BitMapGenerator`) is generated from the parse result inside the game process. The map differs every time, and the color universal design is also applied at this stage
- Generated only in development: the flowchart image `fc_<stage>.png` and the map image `bm_<stage>.png` (for checking). The app bundles `<stage>.dot` and the parse results, but does not create these images
- The LLDB server runs with Apple's LLDB. Without Xcode Command Line Tools, the stage select screen shows how to install them

To distribute it, put the zip on GitHub Releases or a similar place.
The app is not signed, so players have to choose "System Settings > Privacy & Security > Open Anyway" the first time.

## Notes

- When you enter a stage for the first time, macOS may ask for permission to debug (developer tools).
- `mapdata_for_distribute/` is the tracked source of the stages. To change the C source of a stage, edit it here and reflect it in `mapdata/`.
