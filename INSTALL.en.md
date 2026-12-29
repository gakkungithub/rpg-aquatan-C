# Setup (macOS / Windows)

[日本語](INSTALL.md) | English

- macOS: "Requirements (macOS)" and "Steps (macOS)" below
- Playing on Windows: [The distributed version for Windows (dedicated WSL environment)](#the-distributed-version-for-windows-dedicated-wsl-environment)
- Developing on Windows: [Running on Windows (Docker)](#running-on-windows-docker)

## Requirements (macOS)

- A Mac with Apple Silicon
- Xcode Command Line Tools: `xcode-select --install` (needed to compile C programs and for LLDB's debugserver)
- [Homebrew](https://brew.sh/)

## Steps (macOS)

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
3. Adds the margin of macOS icons to `packaging/app_icon.png` (a square PNG of 1024×1024 or larger) with `app_icon.py`, shrinks it to each size with `sips`, and creates the app icon `build/AppIcon.icns` with `iconutil`. To change the icon, replace this PNG (it is also used, processed in the same way, for the game window and the Dock while the game runs). The PNG is one of the following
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

## The distributed version for Windows (dedicated WSL environment)

This version only needs the distributed zip file. Docker Desktop, Git and Python are not needed. The game runs in a Docker container inside a dedicated WSL environment named `AquaDungeonC`.

### What you need

- Windows 11, or Windows 10 21H2 or later, on x64 (Intel / AMD)
- 5GB or more of free disk space
- WSL2 (if it is missing, you are guided through installing it at the first start; administrator permission, an internet connection and a restart are needed)

### How to use it

| To do | How |
|---|---|
| First start | Right-click the zip file, choose "Extract All", and double-click `AquaDungeonC.bat` in it. It takes several minutes |
| Start | Double-click `AquaDungeonC.bat`. Keep the black window open while you play |
| Update | Extract the new zip file, open `AquaDungeonC.bat` in it and answer "y". Your records are kept |
| Export the records | Open `Manage.bat` and choose 1. `achievement.json` and `foot_print.csv` are exported to the `AquaDungeonC` folder in Documents |
| Delete | Open `Manage.bat` and choose 2. The records are exported first, and then only the dedicated environment is deleted (WSL itself and other WSL environments are kept) |

- The files are not signed, so "Windows protected your PC" may appear the first time. Make sure that the file is from the right source, then choose "More info > Run anyway".
- Only the records are carried over by an update. The stage data is replaced with that of the new version.

### If something goes wrong

| Symptom | Cause and what to do |
|---|---|
| `Extract the whole zip file first` | The file was opened without extracting the zip file. Choose "Extract All" first |
| The environment cannot be installed (virtualization is needed) | Enable CPU virtualization in the settings of the PC (BIOS / UEFI) |
| `WSLg is not available` | Run `wsl --update` in PowerShell |
| `Docker Engine did not start` | Quit Docker Desktop and other WSL environments that run Docker, then start again |
| An update stopped halfway | Open the same `AquaDungeonC.bat` again. It continues and restores the records, which also remain in `%LOCALAPPDATA%\AquaDungeonC\backup` |
| The game is frozen and cannot be closed | Run `wsl --terminate AquaDungeonC` in PowerShell (this stops only the environment of this game) |

**Running `wsl --unregister AquaDungeonC` directly also deletes the records, and they cannot be recovered.** Use `Manage.bat` to delete the game.

### Building the distributed files (for developers)

Run this on a Mac or Linux machine where Docker is running. It creates `dist/AquaDungeonC-<version>-windows-x64.zip`.

```bash
APP_VERSION=0.3.0 ./scripts/build_windows.sh
```

- `docker/wsl/`: the contents of the dedicated WSL environment (Debian 13, Docker Engine and the compressed game image). The drives and programs of Windows are disabled in it (`wsl.conf`).
- `docker/compose.wsl.yaml`: settings added on top of `docker/compose.yaml`. The safety restrictions are inherited as they are.
- `packaging/windows/`: the launcher. The processing is in `launcher.ps1`, which must keep working with Windows PowerShell 5.1, which comes with Windows.
- Updating and deleting remove the old environment only when the SHA256 of the exported records matches the originals. The location of the records saved by an update stays in `%LOCALAPPDATA%\AquaDungeonC\pending-restore.txt` until they are restored.

#### Checking the distributed files on a Mac (for developers)

After creating the zip with `build_windows.sh`, you can check the Windows version on a Mac (about 10 minutes; needs a Mac with Apple Silicon and Docker).

```bash
APP_VERSION=0.3.0 ./scripts/check_windows.sh
```

- It takes time, so it is not run for every build. Use it after changing the map generator, the LLDB server, how C is compiled, the C programs of the stages or `docker/`. It is not needed for changes to the screens only.
- The WSL environment is rebuilt for the CPU of the Mac and started in a container, to check that the game starts and that the container restrictions are applied.
- The distributed x86_64 game runs in a virtual machine (QEMU), because LLDB cannot stop at breakpoints under the x86_64 emulation of Docker on a Mac.
- In both, every stage is played automatically to the end, with and without skipping, and the order of the actions is compared with the macOS version. The results and logs remain in `build/windows_check/result/`.
- It uses port 9999, so quit the game before running it.
- The launcher, importing into WSL, the screen and sound of WSLg, and the actual speed can only be checked on a Windows PC.

## Running on Windows (Docker)

This is for developers and runs the game directly from the repository with Docker Desktop. If you only want to play, use the distributed version above.

On Windows, the game itself, the map generator and the LLDB server all run inside a Linux (Debian 13) Docker container. You do not need to install Python, gcc and so on in Windows. Running `python simple.py` directly on Windows does not work.

Starting the game, including the second and later starts, has been checked on Windows 11 23H2 (x86_64).

### Requirements

- Windows 11, or Windows 10 21H2 or later (needed for WSLg, which shows the game as a normal window)
- WSL2: if it is not installed, run `wsl --install --no-distribution` in PowerShell opened as administrator, and restart
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (WSL2 backend): it may require a paid license depending on the size of your organization, so check its terms
- [Git for Windows](https://git-scm.com/)
- Free disk space: the image alone is about 1.3GB. The build cache also takes space, so leave some room

### First run

1. Start Docker Desktop and wait until the bottom left shows "Engine running".
2. In PowerShell, clone the repository and start the game at its root. The first run takes several minutes or more to build the image.

```powershell
git clone https://github.com/gakkungithub/rpg-aquatan-C.git
cd rpg-aquatan-C
.\scripts\run_docker_windows.bat
```

### Starting, updating and quitting

| To do | How |
|---|---|
| Start (normal window, with sound) | `.\scripts\run_docker_windows.bat` (you can also double-click it in Explorer) |
| Start (browser, no sound) | Run `.\scripts\run_docker_windows.bat novnc` and open http://localhost:6080/vnc.html. For when WSLg is not available |
| Update | Run `git pull`, then start as usual (only the changed parts of the image are rebuilt) |
| Quit the game | In a stage, push the Quit game button on the pause screen or the × button of the window (both ask you to confirm). On the stage select screen, close the window (for the browser version, press Ctrl+C in the PowerShell where you started it) |
| Quit Docker (to free memory) | Right-click the whale icon at the bottom right of the taskbar, choose "Quit Docker Desktop", and run `wsl --shutdown` after the icon disappears |

### Where records are kept

Clear records (`achievement.json`), `foot_print.csv` and the stage data remain in the Docker volume `c-programming-dungeon_cpd-data`. **If you delete this volume, for example on the Volumes page of Docker Desktop, the records cannot be recovered.** The stage data is created again at the next start.

### Troubleshooting

| Symptom | Cause and what to do |
|---|---|
| 「Docker が起動していません」 (Docker is not running) or `Internal Server Error for API route` | The Docker engine is not running. Start Docker Desktop, wait for "Engine running", and run it again |
| Docker Desktop stays at "Starting the Docker Engine..." or "Engine stopped" | Restart Windows. If that does not help, update Docker Desktop and run `wsl --update`. It may not proceed while Windows Update is working, so wait for it to finish, or pause it and restart (be sure to resume it later) |
| `Audio is not available` is shown and there is no sound | The game could not connect to the sound server and continues without sound. Quitting Docker Desktop, running `wsl --shutdown` and starting again may restore it |
| `f-string: unmatched '['` | The game is being run directly with Python on Windows. Start it with `run_docker_windows.bat` |
| The whole PC is slow, not only the game | See "When the whole PC is slow" below |
| `VmmemWSL` remains or grows again after `wsl --shutdown` | Docker Desktop or another app has started WSL again. Quit Docker Desktop first. WSL stops by itself some time after nothing uses it. `wslservice.exe` is a waiting service, and it is normal that it remains |
| `docker-scout` uses memory | It is a Docker feature that checks images for vulnerabilities, and this game does not need it. You can end it in Task Manager |

#### When the whole PC is slow

Even if the CPU usage looks normal, the CPU may be running at a reduced speed. Measure for about 20 to 30 seconds with the following command while doing something that feels slow (it only reads values and changes no settings).

```powershell
1..20 | ForEach-Object { $o = Get-CimInstance Win32_OperatingSystem; $d = Get-CimInstance Win32_PerfFormattedData_PerfDisk_PhysicalDisk -Filter "Name='_Total'"; $c = Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation -Filter "Name='_Total'"; [pscustomobject]@{ TotalGB = [math]::Round($o.TotalVisibleMemorySize/1MB,1); FreeGB = [math]::Round($o.FreePhysicalMemory/1MB,1); DiskBusy = 100 - $d.PercentIdleTime; CpuUse = $c.PercentProcessorTime; CpuSpeed = $c.PercentProcessorPerformance }; Start-Sleep 1 } | Format-Table
```

| Column | Suspicious value | Cause and what to do |
|---|---|---|
| `CpuSpeed` (100 is the base speed) | Stays below 50 while `CpuUse` is high | The CPU speed is being limited. Connect the genuine charger, and if that does not help, force a restart. If it keeps happening, have the battery and the PC checked |
| `FreeGB` | Below 1 | Not enough memory. Close other apps |
| `DiskBusy` | Stays near 100 | Waiting for the disk. Wait for Windows Update or the antivirus scan to finish |

It is normal for `CpuSpeed` to vary between about 70 and 140. On a Surface that had not been used for about two years, it had dropped to 12 on average, and both the game and Windows were very slow. A forced restart (shut down, disconnect the charger, and hold the power button for about 20 seconds until the logo appears) brought it back to around 80, and the game became light too. How to force a restart depends on the model.

### How it works (for developers)

`scripts/run_docker_windows.bat` calls `run_docker_windows.ps1`, which starts the service `wslg` or `novnc` of `docker/compose.yaml`. To run it directly from the repository root, use the following commands.

```bash
docker compose -f docker/compose.yaml run --rm --build wslg
docker compose -f docker/compose.yaml run --rm --build --service-ports novnc
```

- Display: the container has no screen of its own. `wslg` passes the sockets of the WSLg display server (X11/Wayland) and sound server (PulseAudio) of Windows into the container, and `novnc` shows a virtual screen (Xvfb, 1024×768) in the browser (noVNC). Use `novnc` where WSLg is not available or to check the game on macOS.
- Data: `mapdata/`, `achievement.json`, `foot_print.csv` and the debuggee's working folder `work/` are placed in the Docker volume `c-programming-dungeon_cpd-data` through the environment variable `CPD_USER_DATA_DIR` (`/data`), so they remain after the container is removed. At startup, only the stages not yet in the volume are copied from `mapdata_for_distribute/` (`docker/entrypoint.sh`).
- Sound: when the game cannot connect to the sound server, it shows a warning and continues without sound (`ensure_mixer` in `simple.py`). With WSLg, the connection sometimes failed from the second start (the cause is unknown).
- Restrictions for safety (`docker/compose.yaml`): the source is read-only, and only the volume and tmpfs are writable. The game runs as a non-root user with all capabilities dropped, and memory, CPU and the number of processes are limited. `wslg` uses no network (`novnc` publishes a port that can only be opened from this PC, to show the game in the browser).
- seccomp: Docker's default seccomp profile forbids `personality(ADDR_NO_RANDOMIZE)`, which LLDB uses to disable address randomization, so programs cannot be launched (`personality set failed: Operation not permitted`). `docker/seccomp-lldb.json` is the default profile of Docker 27.4.0 (moby's `profiles/seccomp/default.json`) with one rule added that allows only this call.
- Processing for Linux (the behavior on macOS does not change): `parse.py` does not use the macOS SDK and receives the location of the builtin headers, which pip's libclang lacks, from `CPD_CLANG_BUILTIN_INCLUDE`. The game compiles with `clang -g -fno-builtin -mllvm -fast-isel=false` instead of gcc (with gcc, the line information differs from macOS and the server loses track of the current line; `-fno-builtin` keeps calls to standard library functions from being replaced with other functions). The server treats standard output as glibc's `stdout`, and normalizes function names such as `scanf@plt` and `__isoc99_scanf` to the names in the source.
- Line endings: Git on Windows may convert line endings to CRLF when cloning (`core.autocrlf=true`), so `.gitattributes` fixes `*.sh` and `docker/` to LF and `*.bat` and `*.ps1` to CRLF (if `entrypoint.sh` has CRLF, `/bin/sh` fails when the container starts).
- Safari on macOS sends the arrow keys as keypad arrows (`KP_Up` and so on), so x11vnc in `novnc` replaces them with normal arrows using `-remap` (`docker/entrypoint.sh`). Without this, the arrow keys do not move the player in Safari.
- Movement is judged from the keys held down, so keys sent only for an instant, for example by automation tools, may not move the player through noVNC (keys pressed by a person work fine).

### Checking the Linux version on macOS (for developers)

You can check the same container on macOS without a Windows machine. The following command starts the container and opens the noVNC page in the browser when it is ready (Docker Desktop must be running; press Ctrl+C to quit, which also stops and removes the container). This checks the behavior on ARM64 Linux; the display and sound through WSLg on Windows and LLDB on x86_64 cannot be checked this way. For normal use on macOS, follow "Steps (macOS)" above without Docker.

```bash
.venv/bin/python simple.py --docker
```

## Notes

- When you enter a stage for the first time, macOS may ask for permission to debug (developer tools).
- `mapdata_for_distribute/` is the tracked source of the stages. To change the C source of a stage, edit it here and reflect it in `mapdata/`.
