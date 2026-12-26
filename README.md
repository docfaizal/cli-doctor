# cli-doctor

Fast, AMOLED-styled **CLI/TUI** toolkit for **MediaStore repair, post-restore cleanup, ART/dexopt turbo, and safe HyperOS 4 (Android 17) optimizations** on rooted Android devices (built around **POCO X7 Pro / `rodin`** with KernelSU, Magisk, or APatch — also works with `adbd root`).

Two matched tools in one repo:
1. **`windows/cli_doctor.py`** — Sleek Python **Rich TUI** over ADB (auto-detects `adbd root` vs `adb shell su`, live percentage progress bars + ETA).
2. **`android/cli-doctor.sh`** — Standalone **zero-dependency POSIX/toybox `sh` script** (strict `LF`, ANSI progress bars) that runs directly in **MT Manager terminal, KernelSU terminal, Termux, or `adb shell`** with zero Python needed on the phone.

## Quick Start

### On Windows (via ADB)
```powershell
python -m pip install -r windows\requirements.txt   # if rich isn't installed yet
python windows\cli_doctor.py                        # interactive Rich TUI
# or double-click Run-CLI-Doctor.bat
```

Fast non-interactive flags:
```powershell
python windows\cli_doctor.py --audit
python windows\cli_doctor.py --all-safe --yes
python windows\cli_doctor.py --dexopt speed-profile
python windows\cli_doctor.py --mediastore-fix
python windows\cli_doctor.py --push-android         # pushes android/cli-doctor.sh to /data/local/tmp/
```

### Directly on Android (MT Manager / KernelSU / Termux)
```sh
su -c 'sh /data/local/tmp/cli-doctor.sh'
# or fast flags:
su -c 'sh /data/local/tmp/cli-doctor.sh --all-safe --yes'
su -c 'sh /data/local/tmp/cli-doctor.sh --dexopt speed-profile'
```

## Features

- **Full Device Audit** — Device, Android/HyperOS version, root mode/manager, storage free, `.nomedia` blockers, MediaProvider DB size, phantom-process monitor, animation scales, dexopt status, and safe-debloat count.
- **MediaStore & MediaProvider Doctor** — Finds & reversibly disables `.nomedia` blockers, triggers `scan_volume external_primary` + broadcast, and optionally clears/rebuilds stuck MediaProvider index cache without touching photos/videos.
- **Timestamp Repair** *(Windows TUI)* — Fast filename-based mtime repair (`IMG_`, `PXL_` incl. ms, `Screenshot_`, WhatsApp `IMG-YYYYMMDD-WA...`) + MediaStore rescan.
- **Permissions, UID/GID & SELinux Repair** — Audits `Android/data`, `Android/obb`, and `Android/media` against `pm list packages -U --user 0` and fixes mismatches with `chown` + `restorecon -RF`.
- **Leftover & Orphan Cleaner** — Finds `.tmp`/`.partial`/`.fenrir-*`, zero-byte media, and orphaned `Android/data|obb|media/<pkg>` folders; **quarantines reversibly** (`.cd-quarantined`, never silently deletes).
- **ART / Dexopt Turbo (Android 17 / HyperOS 4)** — `bg-dexopt-job`, `speed-profile`, `speed` (user apps), or `everything` with per-app live percentage progress bars.
- **Post-Setup Optimizations** — UFS `sm fstrim`, disable Android phantom-process killing, tuned `0.5x` animations, and curated safe HyperOS ads/telemetry/bloat disable + restore (`data/hyperos_debloat.json`).
- **Snapshot & Rollback** — Saves settings snapshots before edits so you can revert anytime.

## Safety Guarantees

- **Zero physical partition writes** (never remounts `/system`, `/vendor`, `/product`, `/odm`, or `/dev/block/*`).
- **Never drops page caches** (`drop_caches`).
- **Never sets `wfc_ims_mode=0`** or touches modem/MTK RIL/Jio 5G SA settings.
- **Never silently deletes user media.**

## Inspiration & Credits

Draws proven command patterns from open-source Android tools:
- **UAD-ng** (safe package debloat categories & reversible user-0 disable/restore)
- **HyperOS-Optimizer / HyperOSUnf\*cker** (Xiaomi ads/telemetry/background tuning)
- **DexForge / aot_compiler** (`cmd package compile` & `bg-dexopt-job` ART workflows)
- **Android MediaProvider & `sm fstrim`** modern scoped-storage maintenance APIs
