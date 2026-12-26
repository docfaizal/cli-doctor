# cli-doctor — Agent & Contributor Instructions

- **Target:** Xiaomi POCO X7 Pro (`rodin`, Dimensity 8400-Ultra) running HyperOS 4 (Android 17) with KernelSU/Magisk/APatch root (also compatible with Android 13–17).
- **Hard Safety Rules (Zero Tolerance):**
  - Never remount or write to physical partitions (`/system`, `/vendor`, `/product`, `/system_ext`, `/odm`, `/dev/block/*`).
  - Never execute `echo 3 > /proc/sys/vm/drop_caches` (or 1/2).
  - Never set `wfc_ims_mode=0` (breaks Indian Jio 5G SA / MTK RIL) or invoke carrier/modem reset commands.
  - Never silently delete user media — quarantine with reversible rename and save rollback snapshots before modifying system settings or packages.
- **Line endings & shell:**
  - Strict **LF** (`\n`) on all `.sh`, `.py`, `.json`, `.yml`, and `.md` files.
  - `android/cli-doctor.sh` MUST stay strict **POSIX/toybox `sh`** (no bashisms: no arrays, no `[[ ]]`, no `declare`, no `source`).
- **Verification:** Run `sh -n android/cli-doctor.sh`, LF checks, and `python -m unittest discover -s windows/tests -v` before pushing.
