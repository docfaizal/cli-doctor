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
- **Explicit preview & approval** before modifying files, settings, or packages.
- **Never silently deletes user media** (quarantine is default; permanent delete requires typing `DELETE`).

## Best & Most Efficient Post-ROMShifter Workflow

After flashing a new ROM (e.g., HyperOS 4 / Android 17) and restoring your apps + data with **ROMShifter** and media with **adb-migrator**, run these steps **in order**:

1. **Snapshot & Audit First** — Run **`[1] Full Device Audit`** (read-only). It shows instantly whether MediaStore is `OK`, needs a `SYNC`, or needs a `REBUILD`, plus checks animations, phantom processes, dexopt, and bloat.
2. **Fix App Ownership & SELinux (`[4]`)** — ROMShifter restores app folders fast, but restored UIDs/GIDs or SELinux labels under `Android/data`, `Android/obb`, or `Android/media` can occasionally drift. Preview and fix mismatches with `chown` + `restorecon -RF`.
3. **Sync MediaStore & Timestamps (`[3]` then `[2]`)** —
   - If you see photos showing "today's date", run **`[3] Timestamp Repair`** *before* syncing.
   - Then run **`[2] MediaStore Doctor`**. If it says **`OK`**, skip straight ahead! Only run **`[S] Sync`** if files are missing, or **`[R] Rebuild DB`** if MediaStore is stuck/empty. Intentional `.nomedia` files (`.thumbnails`, `Android/media/com.whatsapp*`, `Telegram*`, `Backup`, `Sent`, `Private`) are kept untouched automatically.
4. **Clean Leftovers (`[5]`)** — Review orphaned `Android/data|obb|media` folders and leftover temp files with exact reclaimable sizes. Select only what you actually want and choose **Quarantine** first (safe) or **Delete** (`DELETE` confirmation).
5. **Debloat & Post-Setup Optimize (`[8]` then `[7]`)** —
   - Run **`[8] Safe HyperOS Debloat`** to disable ads/analytics/bloat (saves snapshot; reversible anytime).
   - Run **`[7] Post-Setup Optimize`** for UFS `sm fstrim`, phantom-process fix (keeps Termux/root tools alive), and snappy `0.5x` animations.
6. **ART / Dexopt Last (`[6]`)** — After all apps are restored and debloated, run **`speed-profile`** (best balance of launch speed, battery, and storage) or **`bg`** (`bg-dexopt-job`). Use **`speed`** only if you want every user app aggressively AOT-compiled.
7. **Reboot Once** — Let HyperOS settle cleanly. For ongoing phone-only checks without a PC, run **`[P] Push Android Script`** once and invoke `su -c 'sh /data/local/tmp/cli-doctor.sh'` in MT Manager / KernelSU anytime.

## Inspiration & Credits

Draws proven command patterns from open-source Android tools:
- **UAD-ng** (safe package debloat categories & reversible user-0 disable/restore)
- **HyperOS-Optimizer / HyperOSUnf\*cker** (Xiaomi ads/telemetry/background tuning)
- **DexForge / aot_compiler** (`cmd package compile` & `bg-dexopt-job` ART workflows)
- **Android MediaProvider & `sm fstrim`** modern scoped-storage maintenance APIs
