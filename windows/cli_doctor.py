#!/usr/bin/env python3
"""cli-doctor: Fast, AMOLED-styled Rich TUI/CLI for Android (HyperOS 4 / Android 17) over ADB."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

try:
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.progress import (
        BarColumn,
        MofNCompleteColumn,
        Progress,
        SpinnerColumn,
        TaskProgressColumn,
        TextColumn,
        TimeElapsedColumn,
        TimeRemainingColumn,
    )
    from rich.prompt import Confirm, Prompt
    from rich.table import Table
    from rich.theme import Theme
except ImportError:
    print("Missing dependency 'rich'. Install with: python -m pip install -r windows/requirements.txt", file=sys.stderr)
    sys.exit(1)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEBLOAT_JSON = REPO_ROOT / "data" / "hyperos_debloat.json"
ANDROID_SH = REPO_ROOT / "android" / "cli-doctor.sh"
SNAPSHOT_DIR = REPO_ROOT / "snapshots"

AMOLED_THEME = Theme(
    {
        "brand": "bold bright_cyan",
        "ok": "bold bright_green",
        "warn": "bold yellow",
        "err": "bold bright_red",
        "muted": "grey62",
        "key": "bold bright_white",
    }
)
console = Console(theme=AMOLED_THEME, highlight=False)

FORBIDDEN_PREFIXES = (
    "/system",
    "/vendor",
    "/product",
    "/system_ext",
    "/odm",
    "/dev/block",
    "/proc",
    "/sys",
)

COMPACT_DT_RE = re.compile(
    r"(?:^|\D)(20[0-2]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])[_-]([01]\d|2[0-3])([0-5]\d)([0-5]\d)(?:\d{1,3})?(?:\D|$)"
)
DASHED_DT_RE = re.compile(
    r"(?:^|\D)(20[0-2]\d)-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])[_ -]([01]\d|2[0-3])[.:-]([0-5]\d)[.:-]([0-5]\d)(?:\D|$)"
)
WA_DATE_RE = re.compile(r"(?:IMG|VID)-(20[0-2]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])-WA\d+", re.IGNORECASE)
PKG_UID_RE = re.compile(r"package:([^\s]+)\s+uid:(\d+)")
PKG_FOLDER_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+$")
INTENTIONAL_NOMEDIA_SEGMENTS = {
    ".thumbnails",
    "thumbnails",
    ".cache",
    "cache",
    "sent",
    "private",
    "backup",
    "backups",
    "stickers",
    ".statuses",
    "statuses",
    "telegram",
    "telegram images",
    "telegram video",
    "telegram audio",
    "telegram documents",
    "telegram files",
    "telegram stories",
    "themes",
    "miui",
    "mihon",
}


def is_intentional_nomedia(nomedia_path: str) -> bool:
    """Returns True for expected/system/app-managed/user-intentional .nomedia folders."""
    norm = nomedia_path.replace("\\", "/").lower()
    if "/android/media/" in norm:
        return True
    parts = [p for p in norm.split("/") if p]
    if parts and parts[-1] == ".nomedia":
        parts = parts[:-1]
    return any(p in INTENTIONAL_NOMEDIA_SEGMENTS or p.startswith(".") for p in parts)


def split_nomedia_paths(paths: Sequence[str]) -> Tuple[List[str], List[str]]:
    """Splits .nomedia paths into (unexpected_blockers, intentional_kept)."""
    unexpected: List[str] = []
    intentional: List[str] = []
    for p in paths:
        if is_intentional_nomedia(p):
            intentional.append(p)
        else:
            unexpected.append(p)
    return unexpected, intentional


MEDIA_EXT_FIND = (
    r"\( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' "
    r"-o -iname '*.heic' -o -iname '*.heif' -o -iname '*.gif' -o -iname '*.dng' "
    r"-o -iname '*.mp4' -o -iname '*.mkv' -o -iname '*.mov' -o -iname '*.webm' -o -iname '*.m4v' \)"
)


def sh_quote(value: str) -> str:
    """Strictly POSIX single-quote escapes a string."""
    return "'" + value.replace("'", "'\\''") + "'"


def is_forbidden_path(path: str) -> bool:
    norm = path.replace("\\", "/").rstrip("/") or "/"
    return any(norm == p or norm.startswith(p + "/") for p in FORBIDDEN_PREFIXES)


def parse_filename_epoch(name: str, now_epoch: Optional[int] = None) -> Optional[int]:
    """Extracts a reasonable local epoch timestamp from common camera/WhatsApp filenames."""
    now = now_epoch if now_epoch is not None else int(time.time())
    min_epoch = 946684800  # 2000-01-01
    max_epoch = now + 86400 * 2

    def check_dt(year: int, month: int, day: int, hour: int, minute: int, second: int) -> Optional[int]:
        try:
            epoch = int(dt.datetime(year, month, day, hour, minute, second).timestamp())
        except ValueError:
            return None
        return epoch if min_epoch <= epoch <= max_epoch else None

    m = COMPACT_DT_RE.search(name)
    if m:
        return check_dt(*(int(x) for x in m.groups()))
    m = DASHED_DT_RE.search(name)
    if m:
        return check_dt(*(int(x) for x in m.groups()))
    m = WA_DATE_RE.search(name)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        return check_dt(y, mo, d, 12, 0, 0)
    return None


def parse_adb_devices(output: str) -> List[Tuple[str, str, str]]:
    """Returns list of (serial, state, model_hint) from `adb devices -l`."""
    devices: List[Tuple[str, str, str]] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        model = ""
        for tok in parts[2:]:
            if tok.startswith("model:"):
                model = tok.split(":", 1)[1].replace("_", " ")
        devices.append((serial, state, model))
    return devices


def load_debloat_list(path: Path = DEBLOAT_JSON) -> List[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("packages", []))


def compute_percent(done: int, total: int) -> float:
    if total <= 0:
        return 100.0
    return max(0.0, min(100.0, (done / total) * 100.0))


def human_size(num_bytes: int) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def is_ignored_cleanup_path(path: str) -> bool:
    """Skips system markers, thumbnails, and top-level dot dirs like /data/media/0/.tmp."""
    norm = path.replace("\\", "/").rstrip("/")
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return True
    name = parts[-1].lower()
    if name == ".nomedia":
        return True
    if any(p.lower() in (".thumbnails", "thumbnails", ".cache", ".transforms", ".picker_transcoded") for p in parts):
        return True
    # Top-level dot directories (e.g. /data/media/0/.tmp) are system/app scratch dirs, not leftover files
    if name == ".tmp" and len(parts) <= 4:
        return True
    if name.endswith(".cd-quarantined"):
        return True
    return False


def parse_selection(raw: str, count: int) -> List[int]:
    """Parses 'all', 'none', '1', '1,3', '1-3' into sorted 0-based unique indices."""
    text = raw.strip().lower()
    if text in ("", "none", "n", "b", "0"):
        return []
    if text in ("all", "a", "*"):
        return list(range(count))
    chosen = set()
    for part in text.split(","):
        tok = part.strip()
        if not tok:
            continue
        if "-" in tok:
            bits = tok.split("-", 1)
            if bits[0].strip().isdigit() and bits[1].strip().isdigit():
                start, end = int(bits[0].strip()), int(bits[1].strip())
                if start > end:
                    start, end = end, start
                for idx in range(start, end + 1):
                    if 1 <= idx <= count:
                        chosen.add(idx - 1)
        elif tok.isdigit():
            idx = int(tok)
            if 1 <= idx <= count:
                chosen.add(idx - 1)
    return sorted(chosen)


def evaluate_mediastore_verdict(
    disk_count: int,
    indexed_count: Optional[int],
    nomedia_count: int,
    query_ok: bool,
) -> Tuple[str, str, str]:
    """Returns (level, headline, detail) where level in {'OK', 'SYNC', 'REBUILD', 'WARN'}."""
    if not query_ok or indexed_count is None:
        return (
            "REBUILD",
            "MediaProvider query failed — rebuild or check permission",
            "Could not read MediaStore rows. Try syncing first; if Gallery/Photo Picker stays empty, clear MediaProvider DB cache.",
        )
    if disk_count >= 20 and indexed_count == 0:
        return (
            "REBUILD",
            "DB REBUILD REQUIRED — MediaStore index is empty",
            f"Found {disk_count} visible media file(s) on disk but 0 indexed rows in MediaStore.",
        )
    diff = disk_count - indexed_count
    if nomedia_count > 0:
        return (
            "SYNC",
            f"SYNC RECOMMENDED — {nomedia_count} unexpected .nomedia blocker(s) found",
            f"Visible disk media: {disk_count}, MediaStore indexed: {indexed_count}. Review unexpected .nomedia markers before rescanning.",
        )
    if diff > max(5, int(disk_count * 0.05)):
        if disk_count >= 100 and indexed_count < disk_count * 0.5:
            return (
                "REBUILD",
                f"DB REBUILD RECOMMENDED — {diff} files missing from index",
                f"Visible disk media: {disk_count}, but MediaStore only indexes {indexed_count} (<50%). A fresh index rebuild is safest.",
            )
        return (
            "SYNC",
            f"SYNC RECOMMENDED — {diff} file(s) missing from MediaStore",
            f"Visible disk media: {disk_count} vs {indexed_count} indexed rows. Run a MediaStore rescan.",
        )
    if indexed_count > disk_count + max(25, int(max(disk_count, 1) * 0.25)):
        return (
            "SYNC",
            f"SYNC/CLEAN RECOMMENDED — ~{indexed_count - disk_count} possible ghost rows",
            f"MediaStore indexes {indexed_count} rows while main visible folders hold {disk_count} files (could be other folders or stale rows).",
        )
    return (
        "OK",
        "OK — MediaStore looks healthy (no sync or rebuild needed)",
        f"Visible disk media ({disk_count}) and MediaStore indexed rows ({indexed_count}) match closely with 0 unexpected .nomedia blockers.",
    )


def clear_screen() -> None:
    if os.name == "nt":
        os.system("cls")
    else:
        os.system("clear")


def pause_return() -> None:
    try:
        input("\nPress Enter to return to menu...")
    except (EOFError, KeyboardInterrupt):
        pass


def make_progress() -> Progress:
    return Progress(
        SpinnerColumn(style="bright_cyan"),
        TextColumn("[bold]{task.description}[/bold]"),
        BarColumn(bar_width=32, style="grey35", complete_style="bright_cyan", finished_style="bright_green"),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TimeRemainingColumn(),
        console=console,
    )


@dataclass
class DeviceInfo:
    serial: str
    model: str
    device: str
    android: str
    sdk: int
    hyperos: str
    kernel: str
    root_mode: str  # "adbd-root", "su", or "none"
    root_manager: str
    storage_summary: str


@dataclass
class MediaStats:
    disk_count: int
    disk_raw_count: int
    indexed_images: int
    indexed_videos: int
    indexed_audio: int
    query_ok: bool
    unexpected_nomedia: List[str]
    intentional_nomedia: List[str]
    top_folders: List[Tuple[str, int]]
    db_pkg: str
    db_size: str

    @property
    def indexed_media_total(self) -> int:
        return self.indexed_images + self.indexed_videos

    @property
    def nomedia_paths(self) -> List[str]:
        return self.unexpected_nomedia + self.intentional_nomedia


class AdbClient:
    """Fast, safe wrapper around official ADB supporting both adbd root and shell su."""

    def __init__(self, serial: Optional[str] = None) -> None:
        self.adb_bin = shutil.which("adb")
        if not self.adb_bin:
            raise RuntimeError("adb not found in PATH. Install Android Platform Tools.")
        self.serial = serial
        self.root_mode = "none"

    def _base_cmd(self) -> List[str]:
        cmd = [self.adb_bin]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd

    def list_devices(self) -> List[Tuple[str, str, str]]:
        proc = subprocess.run([self.adb_bin, "devices", "-l"], capture_output=True, text=True, timeout=15)
        return parse_adb_devices(proc.stdout)

    def select_device(self) -> str:
        devs = [d for d in self.list_devices() if d[1] == "device"]
        if self.serial:
            if any(d[0] == self.serial for d in devs):
                return self.serial
            raise RuntimeError(f"Requested serial '{self.serial}' is not connected/authorized.")
        if not devs:
            raise RuntimeError("No authorized ADB device found. Connect USB or Wireless ADB and authorize.")
        if len(devs) == 1:
            self.serial = devs[0][0]
            return self.serial
        table = Table(title="Authorized Devices", box=box.ROUNDED, border_style="bright_cyan")
        table.add_column("#", style="key")
        table.add_column("Serial")
        table.add_column("Model")
        for idx, (ser, _, model) in enumerate(devs, 1):
            table.add_row(str(idx), ser, model or "Unknown")
        console.print(table)
        pick = Prompt.ask("Select device number", default="1")
        choice = max(1, min(len(devs), int(pick))) if pick.isdigit() else 1
        self.serial = devs[choice - 1][0]
        return self.serial

    def shell(self, command: str, root: bool = False, timeout: int = 120) -> Tuple[int, str, str]:
        if root:
            if self.root_mode == "adbd-root":
                args = self._base_cmd() + ["shell", "-T", command]
            elif self.root_mode == "su":
                args = self._base_cmd() + ["shell", "-T", f"su -c {sh_quote(command)}"]
            else:
                raise RuntimeError("Root access (adbd root or su) is required for this operation.")
        else:
            args = self._base_cmd() + ["shell", "-T", command]
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout.replace("\r\n", "\n"), proc.stderr.replace("\r\n", "\n")

    def push(self, local_path: Path, remote_path: str) -> Tuple[int, str]:
        proc = subprocess.run(
            self._base_cmd() + ["push", str(local_path), remote_path],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return proc.returncode, (proc.stdout + proc.stderr).strip()

    def probe(self) -> DeviceInfo:
        self.select_device()
        rc, out, _ = self.shell("id -u", root=False, timeout=15)
        if rc == 0 and out.strip() == "0":
            self.root_mode = "adbd-root"
        else:
            rc2, out2, _ = self.shell("su -c 'id -u'", root=False, timeout=15)
            if rc2 == 0 and out2.strip().splitlines()[-1:] == ["0"]:
                self.root_mode = "su"
            else:
                self.root_mode = "none"

        use_root = self.root_mode != "none"
        probe_cmd = (
            'echo "MODEL=$(getprop ro.product.marketname)"; '
            'echo "MODEL2=$(getprop ro.product.model)"; '
            'echo "DEV=$(getprop ro.product.device)"; '
            'echo "AND=$(getprop ro.build.version.release)"; '
            'echo "SDK=$(getprop ro.build.version.sdk)"; '
            'echo "OS=$(getprop ro.mi.os.version.name)"; '
            'echo "KERN=$(uname -r)"; '
            'echo "DF=$(df -h /data 2>/dev/null | tail -n 1)"; '
            'if [ -e /data/adb/ksu ] || [ -e /data/adb/ksud ]; then echo "MGR=KernelSU"; '
            'elif [ -e /data/adb/ap ]; then echo "MGR=APatch"; '
            'elif command -v magisk >/dev/null 2>&1 || [ -e /data/adb/magisk ]; then echo "MGR=Magisk"; '
            'elif [ "$(id -u)" = "0" ]; then echo "MGR=adbd-root"; else echo "MGR=none"; fi'
        )
        _, raw, _ = self.shell(probe_cmd, root=use_root, timeout=20)
        kv: Dict[str, str] = {}
        for line in raw.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()
        model = kv.get("MODEL") or kv.get("MODEL2") or "Android Device"
        df_parts = kv.get("DF", "").split()
        storage = f"{df_parts[3]} free / {df_parts[1]}" if len(df_parts) >= 4 else "Unknown"
        return DeviceInfo(
            serial=self.serial or "",
            model=model,
            device=kv.get("DEV", "unknown"),
            android=kv.get("AND", "?"),
            sdk=int(kv["SDK"]) if kv.get("SDK", "").isdigit() else 0,
            hyperos=kv.get("OS") or "Stock/Custom",
            kernel=kv.get("KERN", "?"),
            root_mode=self.root_mode,
            root_manager=kv.get("MGR", "none"),
            storage_summary=storage,
        )


def render_banner(info: DeviceInfo) -> None:
    root_badge = (
        f"[ok]ROOT ({info.root_mode} / {info.root_manager})[/ok]"
        if info.root_mode != "none"
        else "[warn]NON-ROOT (limited)[/warn]"
    )
    body = (
        f"[key]{info.model}[/key] [muted]({info.device})[/muted]   "
        f"Android [brand]{info.android}[/brand] (SDK {info.sdk})   "
        f"OS [brand]{info.hyperos}[/brand]\n"
        f"{root_badge}   Kernel [muted]{info.kernel}[/muted]   "
        f"Storage [ok]{info.storage_summary}[/ok]   Serial [muted]{info.serial}[/muted]"
    )
    console.print(
        Panel(
            body,
            title="[brand]cli-doctor[/brand]  [muted]HyperOS 4 / Android 17 Edition[/muted]",
            border_style="bright_cyan",
            box=box.ROUNDED,
        )
    )


def _count_content_rows(adb: AdbClient, uri: str, use_root: bool) -> Tuple[bool, int]:
    rc, out, _ = adb.shell(
        f"content query --uri {uri} --projection _id 2>/dev/null | grep -c '^Row:' || true",
        root=use_root,
        timeout=35,
    )
    text = out.strip().splitlines()[-1].strip() if out.strip() else ""
    if rc != 0 or not text.isdigit():
        return False, 0
    return True, int(text)


def _top_indexed_folders(adb: AdbClient, use_root: bool, limit: int = 8) -> List[Tuple[str, int]]:
    cmd = (
        "{ content query --uri content://media/external_primary/images/media --projection relative_path 2>/dev/null; "
        "content query --uri content://media/external_primary/video/media --projection relative_path 2>/dev/null; } "
        "| sed -n 's/.*relative_path=//p' | cut -d'/' -f1-3 | grep -v '^$' | sort | uniq -c | sort -rn | head -n "
        f"{limit}"
    )
    _, out, _ = adb.shell(cmd, root=use_root, timeout=45)
    rows: List[Tuple[str, int]] = []
    for line in out.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            rows.append((parts[1].strip().rstrip("/"), int(parts[0])))
    return rows


def collect_media_stats(adb: AdbClient, progress: Optional[Progress] = None, task_id=None) -> MediaStats:
    use_root = adb.root_mode != "none"
    base = "/data/media/0" if use_root else "/sdcard"

    # Scan full shared storage (including Android/media for WhatsApp/Telegram) to match MediaStore scope.
    # Only skip Android/data, Android/obb, .thumbnails/.cache, and folders protected by .nomedia.
    _, nm_raw, _ = adb.shell(
        f"find {base} -maxdepth 7 \\( -path '{base}/Android/data' -o -path '{base}/Android/obb' \\) -prune -o -name '.nomedia' -print 2>/dev/null",
        root=use_root,
        timeout=35,
    )
    all_nomedia = [l.strip() for l in nm_raw.splitlines() if l.strip()]
    unexpected_nm, intentional_nm = split_nomedia_paths(all_nomedia)

    prune_parts = [
        f"-path '{base}/Android/data'",
        f"-path '{base}/Android/obb'",
        "-name '.thumbnails'",
        "-name 'thumbnails'",
        "-name '.cache'",
    ]
    for nm in all_nomedia[:80]:
        parent = nm.rsplit("/", 1)[0]
        prune_parts.append(f"-path {sh_quote(parent)}")
    prune_expr = " -o ".join(prune_parts)
    _, disk_raw, _ = adb.shell(
        f"find {base} -maxdepth 7 \\( {prune_expr} \\) -prune -o -type f {MEDIA_EXT_FIND} -print 2>/dev/null | wc -l",
        root=use_root,
        timeout=55,
    )
    disk_count = int(disk_raw.strip().splitlines()[-1]) if disk_raw.strip() and disk_raw.strip().splitlines()[-1].isdigit() else 0

    _, disk_all_raw, _ = adb.shell(
        f"find {base} -maxdepth 7 \\( -path '{base}/Android/data' -o -path '{base}/Android/obb' \\) -prune -o -type f {MEDIA_EXT_FIND} -print 2>/dev/null | wc -l",
        root=use_root,
        timeout=55,
    )
    disk_raw_count = int(disk_all_raw.strip().splitlines()[-1]) if disk_all_raw.strip() and disk_all_raw.strip().splitlines()[-1].isdigit() else disk_count
    if progress and task_id is not None:
        progress.advance(task_id)

    ok_img, img_cnt = _count_content_rows(adb, "content://media/external_primary/images/media", use_root)
    ok_vid, vid_cnt = _count_content_rows(adb, "content://media/external_primary/video/media", use_root)
    _, aud_cnt = _count_content_rows(adb, "content://media/external_primary/audio/media", use_root)
    top_folders = _top_indexed_folders(adb, use_root, limit=8) if (ok_img and ok_vid) else []
    if progress and task_id is not None:
        progress.advance(task_id)

    _, ms_pkg, _ = adb.shell(
        "pm path com.google.android.providers.media.module >/dev/null 2>&1 && echo com.google.android.providers.media.module || echo com.android.providers.media.module",
        timeout=10,
    )
    db_pkg = ms_pkg.strip() or "com.google.android.providers.media.module"
    _, db_raw, _ = adb.shell(f"du -sh /data/user/0/{db_pkg}/databases 2>/dev/null", root=use_root, timeout=10)
    db_size = db_raw.split()[0] if db_raw.strip() else "n/a"
    if progress and task_id is not None:
        progress.advance(task_id)

    return MediaStats(
        disk_count=disk_count,
        disk_raw_count=disk_raw_count,
        indexed_images=img_cnt,
        indexed_videos=vid_cnt,
        indexed_audio=aud_cnt,
        query_ok=(ok_img and ok_vid),
        unexpected_nomedia=unexpected_nm,
        intentional_nomedia=intentional_nm,
        top_folders=top_folders,
        db_pkg=db_pkg,
        db_size=db_size,
    )


def verdict_badge(level: str) -> str:
    if level == "OK":
        return "[ok]OK[/ok]"
    if level == "SYNC":
        return "[warn]SYNC NEEDED[/warn]"
    if level == "REBUILD":
        return "[err]REBUILD REQ.[/err]"
    return "[warn]CHECK[/warn]"


def save_snapshot(adb: AdbClient, info: DeviceInfo, tag: str = "auto") -> Path:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    snap_path = SNAPSHOT_DIR / f"snapshot-{info.device}-{ts}-{tag}.json"
    use_root = adb.root_mode != "none"

    keys = {
        "window_animation_scale": ("global", "window_animation_scale"),
        "transition_animation_scale": ("global", "transition_animation_scale"),
        "animator_duration_scale": ("global", "animator_duration_scale"),
        "settings_enable_monitor_phantom_procs": ("global", "settings_enable_monitor_phantom_procs"),
    }
    settings = {}
    for name, (ns, key) in keys.items():
        _, out, _ = adb.shell(f"settings get {ns} {key}", root=False, timeout=10)
        settings[name] = out.strip()

    _, phantom_dc, _ = adb.shell("device_config get activity_manager max_phantom_processes", root=use_root, timeout=10)
    _, disabled_raw, _ = adb.shell("pm list packages -d --user 0", root=False, timeout=15)
    disabled = sorted(line.replace("package:", "").strip() for line in disabled_raw.splitlines() if line.startswith("package:"))

    payload = {
        "created_at": dt.datetime.now().isoformat(),
        "device": info.device,
        "model": info.model,
        "android": info.android,
        "hyperos": info.hyperos,
        "settings": settings,
        "max_phantom_processes": phantom_dc.strip(),
        "disabled_packages": disabled,
    }
    snap_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    console.print(f"[ok]Saved rollback snapshot:[/ok] {snap_path}")
    return snap_path


def run_audit(adb: AdbClient, info: DeviceInfo) -> None:
    use_root = adb.root_mode != "none"
    with make_progress() as progress:
        task = progress.add_task("Running full health audit", total=8)

        progress.update(task, description="Checking animation scales")
        _, anim_w, _ = adb.shell("settings get global window_animation_scale", timeout=10)
        _, anim_t, _ = adb.shell("settings get global transition_animation_scale", timeout=10)
        _, anim_a, _ = adb.shell("settings get global animator_duration_scale", timeout=10)
        progress.advance(task)

        progress.update(task, description="Checking phantom process monitor")
        _, phantom_s, _ = adb.shell("settings get global settings_enable_monitor_phantom_procs", timeout=10)
        _, phantom_dc, _ = adb.shell("device_config get activity_manager max_phantom_processes", root=use_root, timeout=10)
        progress.advance(task)

        progress.update(task, description="Scanning MediaStore vs disk")
        ms = collect_media_stats(adb, progress, task)

        progress.update(task, description="Checking ART/dexopt status")
        _, dex_speed, _ = adb.shell("dumpsys package dexopt 2>/dev/null | grep -c 'status=speed' || true", root=use_root, timeout=25)
        speed_count = int(dex_speed.strip().splitlines()[-1]) if dex_speed.strip() and dex_speed.strip().splitlines()[-1].isdigit() else 0
        _, dex_verify, _ = adb.shell("dumpsys package dexopt 2>/dev/null | grep -c 'status=verify' || true", root=use_root, timeout=25)
        verify_count = int(dex_verify.strip().splitlines()[-1]) if dex_verify.strip() and dex_verify.strip().splitlines()[-1].isdigit() else 0
        progress.advance(task)

        progress.update(task, description="Checking safe-debloat packages")
        debloat_list = [p["id"] for p in load_debloat_list()]
        _, inst_raw, _ = adb.shell("pm list packages --user 0", timeout=15)
        installed = {l.replace("package:", "").strip() for l in inst_raw.splitlines() if l.startswith("package:")}
        active_bloat = [p for p in debloat_list if p in installed]
        progress.advance(task)

    ms_level, ms_headline, ms_detail = evaluate_mediastore_verdict(
        disk_count=ms.disk_count,
        indexed_count=ms.indexed_media_total if ms.query_ok else None,
        nomedia_count=len(ms.unexpected_nomedia),
        query_ok=ms.query_ok,
    )

    aw = anim_w.strip()
    anim_ok = aw in ("0", "0.0", "0.5")
    pp_ok = phantom_s.strip() == "false"
    dex_ok = verify_count < 40 and speed_count > 10
    bloat_ok = len(active_bloat) == 0

    excluded_cnt = max(0, ms.disk_raw_count - ms.disk_count)
    table = Table(title="Device Health & MediaStore Audit", box=box.ROUNDED, border_style="bright_cyan")
    table.add_column("Area", style="key")
    table.add_column("Details")
    table.add_column("Verdict")
    table.add_row(
        "MediaStore Index",
        f"Visible disk: {ms.disk_count} ({excluded_cnt} excluded in .thumbnails/.nomedia)\nIndexed: {ms.indexed_images} img + {ms.indexed_videos} vid ({ms.indexed_audio} audio) · DB: {ms.db_size}",
        verdict_badge(ms_level),
    )
    table.add_row(
        ".nomedia Markers",
        f"{len(ms.unexpected_nomedia)} unexpected blocker(s) · {len(ms.intentional_nomedia)} intentional (kept)",
        "[ok]OK[/ok]" if not ms.unexpected_nomedia else "[warn]BLOCKING[/warn]",
    )
    table.add_row(
        "ART / Dexopt",
        f"speed*: {speed_count} packages · verify-only: {verify_count}",
        "[ok]OPTIMIZED[/ok]" if dex_ok else "[warn]RUN DEXOPT[/warn]",
    )
    table.add_row(
        "Animations (W/T/A)",
        f"{aw} / {anim_t.strip()} / {anim_a.strip()}",
        "[ok]SNAPPY[/ok]" if anim_ok else "[warn]1.0x (TUNABLE)[/warn]",
    )
    table.add_row(
        "Phantom Process Kill",
        f"monitor={phantom_s.strip()} (max={phantom_dc.strip()})",
        "[ok]OFF (GOOD)[/ok]" if pp_ok else "[warn]ACTIVE[/warn]",
    )
    table.add_row(
        "Safe HyperOS Bloat",
        f"{len(active_bloat)} curated ad/telemetry/bloat package(s) active",
        "[ok]LEAN[/ok]" if bloat_ok else "[warn]DEBLOATABLE[/warn]",
    )
    console.print(table)

    recs: List[str] = []
    if ms_level == "REBUILD":
        recs.append(f"[err]• MediaStore:[/err] {ms_headline} — open [key][2] MediaStore Doctor → Rebuild[/key].")
    elif ms_level == "SYNC":
        recs.append(f"[warn]• MediaStore:[/warn] {ms_headline} — open [key][2] MediaStore Doctor → Sync[/key].")
    if not dex_ok:
        recs.append("[warn]• ART / Dexopt:[/warn] Many apps are unoptimized — run [key][6] ART / Dexopt Turbo → speed-profile[/key].")
    if not anim_ok or not pp_ok:
        recs.append("[warn]• Post-Setup:[/warn] Run [key][7] Post-Setup Optimize[/key] for fstrim, phantom fix & 0.5x animations.")
    if not bloat_ok:
        recs.append(f"[warn]• Bloat:[/warn] {len(active_bloat)} safe package(s) can be disabled in [key][8] Safe HyperOS Debloat[/key].")

    if recs:
        panel_title = "[warn]Recommended Actions[/warn]"
        border = "yellow" if ms_level != "REBUILD" else "bright_red"
        body = f"{ms_detail}\n\n" + "\n".join(recs)
    else:
        panel_title = "[ok]Overall Verdict: ALL HEALTHY[/ok]"
        border = "bright_green"
        body = f"{ms_headline}\n{ms_detail}\n\nNo sync, rebuild, or cleanup is required right now."
    console.print(Panel(body, title=panel_title, border_style=border, box=box.ROUNDED))


def _print_media_card(title: str, stats: MediaStats) -> str:
    level, headline, detail = evaluate_mediastore_verdict(
        disk_count=stats.disk_count,
        indexed_count=stats.indexed_media_total if stats.query_ok else None,
        nomedia_count=len(stats.unexpected_nomedia),
        query_ok=stats.query_ok,
    )
    excluded_cnt = max(0, stats.disk_raw_count - stats.disk_count)
    border = {"OK": "bright_green", "SYNC": "yellow", "REBUILD": "bright_red"}.get(level, "yellow")
    body = (
        f"Status   : {verdict_badge(level)}  {headline}\n"
        f"Visible  : [key]{stats.disk_count}[/key] photo/video files (full storage incl. Android/media)  [muted](+{excluded_cnt} excluded in .thumbnails/.nomedia)[/muted]\n"
        f"Indexed  : [key]{stats.indexed_images}[/key] images + [key]{stats.indexed_videos}[/key] videos = [key]{stats.indexed_media_total}[/key]  (audio: {stats.indexed_audio})\n"
        f".nomedia : [key]{len(stats.unexpected_nomedia)}[/key] unexpected blocker(s) · [ok]{len(stats.intentional_nomedia)}[/ok] intentional (kept)   DB: {stats.db_size}\n"
        f"[muted]{detail}[/muted]"
    )
    console.print(Panel(body, title=f"[brand]{title}[/brand]", border_style=border, box=box.ROUNDED))
    if title.endswith("(Before)") and stats.top_folders:
        ft = Table(title="Top Indexed Folders (photos + videos)", box=box.SIMPLE, show_header=True)
        ft.add_column("Folder", style="key")
        ft.add_column("Indexed", justify="right", style="brand")
        for folder, count in stats.top_folders:
            ft.add_row(folder, str(count))
        console.print(ft)
    return level


def fix_mediastore(adb: AdbClient, info: DeviceInfo, yes: bool = False) -> None:
    use_root = adb.root_mode != "none"
    with make_progress() as progress:
        task = progress.add_task("Diagnosing MediaStore health", total=3)
        before = collect_media_stats(adb, progress, task)

    level = _print_media_card("MediaStore Diagnosis (Before)", before)

    if before.unexpected_nomedia:
        console.print("[warn]Unexpected .nomedia markers (possible accidental blockers):[/warn]")
        for i, m in enumerate(before.unexpected_nomedia[:15], 1):
            console.print(f"  [key]{i}.[/key] {m}")
    if before.intentional_nomedia:
        console.print(f"[muted]Intentional .nomedia markers kept untouched ({len(before.intentional_nomedia)}):[/muted]")
        for m in before.intentional_nomedia[:10]:
            console.print(f"  [muted]• {m} (kept)[/muted]")

    if yes:
        action = "rebuild" if (level == "REBUILD" and use_root) else ("sync" if level != "OK" else "none")
    else:
        default_act = "r" if (level == "REBUILD" and use_root) else ("s" if level != "OK" else "b")
        console.print(
            "\n[key]Actions:[/key]  "
            "[brand][S][/brand] Sync & Rescan (keeps .nomedia)   "
            "[brand][N][/brand] Disable unexpected .nomedia   "
            "[err][R][/err] Full DB Rebuild (root, keeps files)   "
            "[muted][B][/muted] Back to menu"
        )
        raw_act = Prompt.ask("Choose action", default=default_act).strip().lower()
        if raw_act == "b":
            return
        action = {"s": "sync", "n": "nomedia", "r": "rebuild"}.get(raw_act, "sync")

    if action == "none":
        console.print("[ok]MediaStore is already healthy — nothing to run.[/ok]")
        return

    if action == "nomedia":
        if not before.unexpected_nomedia:
            console.print("[ok]No unexpected .nomedia blockers found. All intentional markers kept safely.[/ok]")
            return
        pick_raw = "all" if yes else Prompt.ask(
            "Enter #s to disable (e.g. 1,2), 'all', or 'none'",
            default="none",
        ).strip().lower()
        if pick_raw in ("none", "n", "b", ""):
            console.print("[muted]Kept all .nomedia markers untouched.[/muted]")
            return
        chosen = (
            before.unexpected_nomedia
            if pick_raw == "all"
            else [
                before.unexpected_nomedia[int(tok.strip()) - 1]
                for tok in pick_raw.split(",")
                if tok.strip().isdigit() and 1 <= int(tok.strip()) <= len(before.unexpected_nomedia)
            ]
        )
        if not chosen:
            console.print("[warn]No valid entries selected.[/warn]")
            return
        with make_progress() as progress:
            task = progress.add_task("Disabling selected .nomedia", total=len(chosen))
            for m in chosen:
                target = m.rsplit("/", 1)[0] + "/.cd-nomedia-disabled"
                adb.shell(f"mv -n -- {sh_quote(m)} {sh_quote(target)}", root=use_root, timeout=10)
                progress.advance(task)
        console.print(f"[ok]Disabled {len(chosen)} marker(s). Run Sync so Gallery/Photo Picker refreshes.[/ok]")
        return

    if action == "rebuild":
        if not use_root:
            console.print("[err]Root is required to clear/rebuild MediaProvider DB cache.[/err]")
            return
        if not yes and not Confirm.ask(
            f"Clear index cache for {before.db_pkg} and trigger full rebuild? (Photos/videos are NOT deleted)",
            default=False,
        ):
            return
        with make_progress() as progress:
            task = progress.add_task("Rebuilding MediaProvider DB", total=3)
            adb.shell(f"am force-stop {before.db_pkg}", root=True, timeout=15)
            progress.advance(task)
            adb.shell(f"pm clear --user 0 {before.db_pkg} && restorecon -RF /data/data/{before.db_pkg} 2>/dev/null || true", root=True, timeout=30)
            progress.advance(task)
            adb.shell("content call --uri content://media --method scan_volume --arg external_primary", root=True, timeout=60)
            progress.advance(task)
        console.print("[ok]MediaProvider DB reset & rebuild started. Allow 1–3 minutes for indexing to finish.[/ok]")
        return

    # Sync / Rescan
    with make_progress() as progress:
        task = progress.add_task("Syncing MediaStore", total=2)
        adb.shell("content call --uri content://media --method scan_volume --arg external_primary", root=use_root, timeout=60)
        progress.advance(task)
        adb.shell("am broadcast -a android.intent.action.MEDIA_MOUNTED -d file:///sdcard 2>/dev/null || true", root=use_root, timeout=15)
        progress.advance(task)

    with make_progress() as progress:
        task = progress.add_task("Verifying MediaStore after sync", total=3)
        after = collect_media_stats(adb, progress, task)

    diff = after.indexed_media_total - before.indexed_media_total
    delta = f"+{diff}" if diff > 0 else str(diff)
    cmp = Table(title="Before vs After Sync", box=box.ROUNDED, border_style="bright_cyan")
    cmp.add_column("Metric", style="key")
    cmp.add_column("Before")
    cmp.add_column("After")
    cmp.add_row("Indexed photos+videos", str(before.indexed_media_total), f"{after.indexed_media_total} ({delta})")
    cmp.add_row(".nomedia blockers", str(len(before.nomedia_paths)), str(len(after.nomedia_paths)))
    console.print(cmp)
    _print_media_card("MediaStore Result (After)", after)


def repair_timestamps(adb: AdbClient, yes: bool = False) -> None:
    use_root = adb.root_mode != "none"
    base = "/data/media/0" if use_root else "/sdcard"
    folders = ["DCIM/Camera", "Pictures", "Movies", "Download"]

    entries: List[Tuple[str, int]] = []
    with make_progress() as progress:
        task = progress.add_task("Scanning media timestamps", total=len(folders))
        for folder in folders:
            full = f"{base}/{folder}"
            _, raw, _ = adb.shell(
                f"if [ -d {sh_quote(full)} ]; then find {sh_quote(full)} -maxdepth 3 -type f -exec stat -c '%Y|%n' {{}} + 2>/dev/null; fi",
                root=use_root,
                timeout=30,
            )
            for line in raw.splitlines():
                if "|" not in line:
                    continue
                mtime_s, path = line.split("|", 1)
                if mtime_s.isdigit():
                    entries.append((path, int(mtime_s)))
            progress.advance(task)

    drift: List[Tuple[str, int, int]] = []
    for path, cur_epoch in entries:
        name = path.rsplit("/", 1)[-1]
        if not name.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic", ".mp4", ".mov", ".mkv")):
            continue
        target = parse_filename_epoch(name)
        if target and abs(target - cur_epoch) >= 60:
            drift.append((path, cur_epoch, target))

    if not drift:
        console.print(Panel(f"[ok]OK — No drifted timestamps found across {len(entries)} file(s).[/ok]", title="[brand]Timestamp Check[/brand]", border_style="bright_green"))
        return

    console.print(f"[warn]ACTION RECOMMENDED: {len(drift)} file(s) have drifted dates.[/warn]")
    for path, cur_e, tgt_e in drift[:10]:
        console.print(f"  • {path.rsplit('/', 1)[-1]}: {dt.date.fromtimestamp(cur_e)} -> {dt.date.fromtimestamp(tgt_e)}")
    if not yes and not Confirm.ask(f"Repair mtime on {len(drift)} file(s) and rescan MediaStore?", default=True):
        return

    fixed = 0
    with make_progress() as progress:
        task = progress.add_task("Repairing file dates", total=len(drift))
        for path, _, target in drift:
            rc, _, _ = adb.shell(f"touch -d @{target} -- {sh_quote(path)}", root=use_root, timeout=10)
            if rc == 0:
                fixed += 1
            progress.advance(task)
    adb.shell("content call --uri content://media --method scan_volume --arg external_primary", root=use_root, timeout=60)
    console.print(f"[ok]Repaired {fixed}/{len(drift)} timestamps and triggered MediaStore rescan.[/ok]")


def fix_permissions(adb: AdbClient, yes: bool = False) -> None:
    if adb.root_mode == "none":
        console.print("[err]Root is required to inspect/fix Android/data and Android/obb ownership.[/err]")
        return
    _, pm_raw, _ = adb.shell("pm list packages -U --user 0", root=True, timeout=20)
    uid_map = {m.group(1): int(m.group(2)) for line in pm_raw.splitlines() if (m := PKG_UID_RE.search(line))}
    targets = [
        ("/data/media/0/Android/data", 1078, False),
        ("/data/media/0/Android/obb", 1079, False),
        ("/data/media/0/Android/media", 1023, True),
    ]
    issues: List[Tuple[str, str, int, int, int, int]] = []
    with make_progress() as progress:
        task = progress.add_task("Auditing app storage UID/GID", total=len(targets))
        for base, exp_gid, is_media in targets:
            _, raw, _ = adb.shell(
                f"if [ -d {sh_quote(base)} ]; then for d in {sh_quote(base)}/*; do [ -e \"$d\" ] || continue; stat -c '%n|%u|%g' \"$d\" 2>/dev/null; done; fi",
                root=True,
                timeout=30,
            )
            for line in raw.splitlines():
                parts = line.split("|")
                if len(parts) != 3:
                    continue
                path, cu_s, cg_s = parts
                pkg = path.rsplit("/", 1)[-1]
                if pkg not in uid_map or not cu_s.isdigit() or not cg_s.isdigit():
                    continue
                cu, cg = int(cu_s), int(cg_s)
                eu = 1023 if is_media else uid_map[pkg]
                eg = exp_gid
                if (not is_media and cu != eu) or (cg != eg and cg != eu):
                    issues.append((pkg, path, cu, cg, eu, eg))
            progress.advance(task)

    if not issues:
        console.print(Panel("[ok]OK — All Android/data, obb, and media folders have healthy ownership.[/ok]", title="[brand]Permissions & SELinux[/brand]", border_style="bright_green"))
        return

    table = Table(title=f"ACTION RECOMMENDED — Ownership Mismatches ({len(issues)})", box=box.ROUNDED, border_style="yellow")
    table.add_column("Package")
    table.add_column("Current")
    table.add_column("Expected")
    for pkg, _, cu, cg, eu, eg in issues[:15]:
        table.add_row(pkg, f"{cu}:{cg}", f"{eu}:{eg}")
    console.print(table)
    if not yes and not Confirm.ask(f"Repair ownership + restorecon on {len(issues)} folder(s)?", default=True):
        return

    fixed = 0
    with make_progress() as progress:
        task = progress.add_task("Fixing ownership & SELinux", total=len(issues))
        for _, path, _, _, eu, eg in issues:
            if is_forbidden_path(path):
                progress.advance(task)
                continue
            rc, _, _ = adb.shell(f"chown -R {eu}:{eg} {sh_quote(path)} && restorecon -RF {sh_quote(path)} 2>/dev/null || true", root=True, timeout=60)
            if rc == 0:
                fixed += 1
            progress.advance(task)
    console.print(f"[ok]Repaired {fixed}/{len(issues)} app storage folder(s).[/ok]")


def _measure_path_bytes(adb: AdbClient, path: str, use_root: bool) -> int:
    q = sh_quote(path)
    _, out, _ = adb.shell(
        f"if [ -d {q} ]; then du -sk {q} 2>/dev/null | cut -f1; else stat -c '%s' {q} 2>/dev/null; fi",
        root=use_root,
        timeout=15,
    )
    val = out.strip().splitlines()[-1].strip() if out.strip() else ""
    if not val.isdigit():
        return 0
    # Check if directory to convert KiB to bytes
    rc_d, _, _ = adb.shell(f"[ -d {q} ]", root=use_root, timeout=5)
    return int(val) * 1024 if rc_d == 0 else int(val)


def run_cleanup(adb: AdbClient, yes: bool = False) -> None:
    use_root = adb.root_mode != "none"
    raw_items: List[Tuple[str, str]] = []
    seen = set()

    def add_item(kind: str, path: str) -> None:
        p = path.strip()
        if not p or p in seen or is_ignored_cleanup_path(p) or is_forbidden_path(p):
            return
        seen.add(p)
        raw_items.append((kind, p))

    with make_progress() as progress:
        task = progress.add_task("Scanning leftovers & orphans", total=3)
        base = "/data/media/0" if use_root else "/sdcard"

        progress.update(task, description="Scanning temp/stage leftovers")
        _, tmp_raw, _ = adb.shell(
            f"find {base} -maxdepth 4 \\( -path '{base}/Android/data' -o -path '{base}/Android/obb' -o -name '.thumbnails' -o -name 'thumbnails' -o -name '.cache' -o -name '.transforms' -o -name '.picker_transcoded' \\) -prune -o \\( -type f \\( -name '*.tmp' -o -name '*.partial' -o -name '*.crdownload' \\) -o -type d -name '.fenrir-*' \\) -print 2>/dev/null",
            root=use_root,
            timeout=30,
        )
        for line in tmp_raw.splitlines():
            add_item("temp/stage", line)
        progress.advance(task)

        progress.update(task, description="Scanning zero-byte media")
        _, zero_raw, _ = adb.shell(
            f"find {base}/DCIM {base}/Pictures {base}/Movies {base}/Download -maxdepth 4 \\( -name '.thumbnails' -o -name 'thumbnails' -o -name '.cache' \\) -prune -o -type f -size 0 ! -name '.nomedia' -print 2>/dev/null",
            root=use_root,
            timeout=25,
        )
        for line in zero_raw.splitlines():
            add_item("zero-byte", line)
        progress.advance(task)

        progress.update(task, description="Scanning orphaned app folders")
        if use_root:
            _, inst_raw, _ = adb.shell("pm list packages --user 0", root=True, timeout=15)
            installed = {l.replace("package:", "").strip() for l in inst_raw.splitlines() if l.startswith("package:")}
            for obase in ("/data/media/0/Android/data", "/data/media/0/Android/obb", "/data/media/0/Android/media"):
                _, ls_raw, _ = adb.shell(f"ls -1 {obase} 2>/dev/null", root=True, timeout=15)
                for pkg in ls_raw.splitlines():
                    pkg = pkg.strip()
                    if PKG_FOLDER_RE.match(pkg) and pkg not in installed:
                        add_item("orphan-app", f"{obase}/{pkg}")
        progress.advance(task)

    if not raw_items:
        console.print(Panel("[ok]OK — Storage is clean. No temp leftovers, zero-byte media, or orphan app folders found.[/ok]", title="[brand]Leftovers & Orphans[/brand]", border_style="bright_green"))
        return

    sized: List[Tuple[str, str, int]] = []
    with make_progress() as progress:
        task = progress.add_task("Calculating reclaimable sizes", total=len(raw_items))
        for kind, path in raw_items:
            sz = _measure_path_bytes(adb, path, use_root)
            sized.append((kind, path, sz))
            progress.advance(task)
    sized.sort(key=lambda row: row[2], reverse=True)
    total_bytes = sum(row[2] for row in sized)

    table = Table(
        title=f"Cleanup Candidates ({len(sized)} items · {human_size(total_bytes)} total reclaimable)",
        box=box.ROUNDED,
        border_style="yellow",
    )
    table.add_column("#", style="brand", justify="right")
    table.add_column("Type", style="warn")
    table.add_column("Size", justify="right", style="ok")
    table.add_column("Path")
    for idx, (kind, path, sz) in enumerate(sized, 1):
        table.add_row(str(idx), kind, human_size(sz), path)
    console.print(table)
    console.print("[muted]Skipped automatically: .nomedia, .thumbnails/, thumbnails/, .cache/, and top-level .tmp.[/muted]")

    if yes:
        selected_indices = list(range(len(sized)))
        mode = "q"
    else:
        raw_sel = Prompt.ask("Select item #s (e.g. 1, 1,3, 1-3, 'all', or 'none')", default="none")
        selected_indices = parse_selection(raw_sel, len(sized))
        if not selected_indices:
            console.print("[muted]No items selected — nothing modified.[/muted]")
            return
        mode = Prompt.ask(
            "Action: [Q] Quarantine (reversible) / [D] Delete permanently / [B] Cancel",
            choices=["q", "d", "b"],
            default="q",
        )
        if mode == "b":
            return

    chosen = [sized[i] for i in selected_indices]
    reclaim_bytes = sum(r[2] for r in chosen)
    action_label = "Quarantine (rename to .cd-quarantined)" if mode == "q" else "PERMANENTLY DELETE"

    preview_lines = [f"• [{k}] {p} ({human_size(sz)})" for k, p, sz in chosen[:12]]
    if len(chosen) > 12:
        preview_lines.append(f"…and {len(chosen) - 12} more item(s)")
    console.print(
        Panel(
            f"[bold]{action_label}[/bold] — {len(chosen)} item(s) · Frees approx. [ok]{human_size(reclaim_bytes)}[/ok]\n\n"
            + "\n".join(preview_lines),
            title="[warn]Confirm Affected Items[/warn]",
            border_style="bright_red" if mode == "d" else "yellow",
            box=box.ROUNDED,
        )
    )
    if not yes:
        if mode == "d":
            typed = Prompt.ask("Type DELETE to permanently remove these items (anything else cancels)", default="")
            if typed.strip() != "DELETE":
                console.print("[muted]Cancelled — nothing deleted.[/muted]")
                return
        elif not Confirm.ask(f"Proceed to quarantine {len(chosen)} item(s)?", default=False):
            return

    done_count = 0
    freed_bytes = 0
    with make_progress() as progress:
        task = progress.add_task("Quarantining" if mode == "q" else "Deleting", total=len(chosen))
        for _, path, sz in chosen:
            if is_forbidden_path(path):
                progress.advance(task)
                continue
            if mode == "d":
                rc, _, _ = adb.shell(f"rm -rf -- {sh_quote(path)}", root=use_root, timeout=30)
            else:
                parent, name = path.rsplit("/", 1)
                target = f"{parent}/.{name}.cd-quarantined"
                rc, _, _ = adb.shell(f"mv -n -- {sh_quote(path)} {sh_quote(target)}", root=use_root, timeout=15)
            if rc == 0:
                done_count += 1
                freed_bytes += sz
            progress.advance(task)

    if mode == "d":
        console.print(f"[ok]OK — Deleted {done_count}/{len(chosen)} item(s), freed ~{human_size(freed_bytes)}.[/ok]")
    else:
        console.print(f"[ok]OK — Quarantined {done_count}/{len(chosen)} item(s) (~{human_size(freed_bytes)} reclaimable if removed later).[/ok]")


def run_dexopt(adb: AdbClient, mode: str, yes: bool = False) -> None:
    use_root = adb.root_mode != "none"
    if mode == "bg":
        with make_progress() as progress:
            task = progress.add_task("Running ART bg-dexopt-job", total=1)
            rc, out, err = adb.shell("cmd package bg-dexopt-job", root=use_root, timeout=600)
            progress.advance(task)
        if rc == 0:
            console.print(f"[ok]OK — bg-dexopt-job completed.[/ok] {out.strip()}")
        else:
            console.print(f"[err]bg-dexopt-job failed:[/err] {err or out}")
        return

    _, pkg_raw, _ = adb.shell("pm list packages -3 --user 0" if mode == "speed" else "pm list packages --user 0", timeout=20)
    pkgs = sorted(l.replace("package:", "").strip() for l in pkg_raw.splitlines() if l.startswith("package:"))
    if not pkgs:
        console.print("[warn]No packages returned.[/warn]")
        return
    if not yes and not Confirm.ask(f"Compile {len(pkgs)} package(s) with mode '{mode}'?", default=True):
        return

    ok_count = 0
    fail_count = 0
    with make_progress() as progress:
        task = progress.add_task(f"Dexopt ({mode})", total=len(pkgs))
        for pkg in pkgs:
            rc, _, _ = adb.shell(f"cmd package compile -m {mode} -f {sh_quote(pkg)}", root=use_root, timeout=120)
            if rc == 0:
                ok_count += 1
            else:
                fail_count += 1
            progress.advance(task)
    console.print(f"[ok]OK — ART compile ({mode}) finished:[/ok] {ok_count} succeeded, {fail_count} skipped/failed.")


def run_system_optimizations(adb: AdbClient, info: DeviceInfo, yes: bool = False) -> None:
    use_root = adb.root_mode != "none"
    console.print(
        Panel(
            "• [key]Storage TRIM:[/key] sm fstrim (keeps UFS write speeds healthy)\n"
            "• [key]Phantom Process Fix:[/key] settings_enable_monitor_phantom_procs = false, max_phantom_processes = 2147483647\n"
            "• [key]Animations:[/key] window / transition / animator scale = 0.5x\n\n"
            "[muted]A rollback snapshot will be saved first so you can restore anytime from [9].[/muted]",
            title="[warn]Confirm Post-Setup Optimizations[/warn]",
            border_style="yellow",
            box=box.ROUNDED,
        )
    )
    if not yes and not Confirm.ask("Apply these 3 optimizations now?", default=True):
        return
    save_snapshot(adb, info, tag="pre-opt")

    steps = [
        ("Running UFS fstrim", lambda: adb.shell("sm fstrim", root=use_root, timeout=120)),
        ("Disabling phantom process monitor", lambda: adb.shell("settings put global settings_enable_monitor_phantom_procs false && device_config put activity_manager max_phantom_processes 2147483647", root=use_root, timeout=15)),
        ("Tuning animations to 0.5x", lambda: adb.shell("settings put global window_animation_scale 0.5 && settings put global transition_animation_scale 0.5 && settings put global animator_duration_scale 0.5", root=False, timeout=15)),
    ]
    with make_progress() as progress:
        task = progress.add_task("Applying optimizations", total=len(steps))
        for label, fn in steps:
            progress.update(task, description=label)
            fn()
            progress.advance(task)
    console.print("[ok]OK — Core post-setup optimizations applied (rollback snapshot saved).[/ok]")


def run_debloat(adb: AdbClient, info: DeviceInfo, restore: bool = False, yes: bool = False) -> None:
    pkgs = load_debloat_list()
    if not pkgs:
        console.print("[err]Debloat list missing.[/err]")
        return
    if restore:
        if not yes and not Confirm.ask("Re-enable / restore all packages from safe debloat list?", default=True):
            return
        with make_progress() as progress:
            task = progress.add_task("Restoring packages", total=len(pkgs))
            for item in pkgs:
                pid = item["id"]
                adb.shell(f"cmd package install-existing --user 0 {pid} 2>/dev/null || true; pm enable --user 0 {pid} 2>/dev/null || true", root=adb.root_mode != "none", timeout=15)
                progress.advance(task)
        console.print("[ok]OK — Restore pass finished.[/ok]")
        return

    _, inst_raw, _ = adb.shell("pm list packages --user 0", timeout=15)
    installed = {l.replace("package:", "").strip() for l in inst_raw.splitlines() if l.startswith("package:")}
    found = [p for p in pkgs if p["id"] in installed]
    if not found:
        console.print(Panel("[ok]OK — No safe-debloat packages are currently enabled.[/ok]", title="[brand]HyperOS Debloat[/brand]", border_style="bright_green"))
        return

    table = Table(title=f"Safe HyperOS Debloat ({len(found)} installed)", box=box.ROUNDED, border_style="bright_cyan")
    table.add_column("Category", style="warn")
    table.add_column("Package", style="key")
    table.add_column("Description", style="muted")
    for p in found:
        table.add_row(p["category"], p["id"], p["desc"])
    console.print(table)
    if not yes and not Confirm.ask(f"Disable these {len(found)} safe bloat/ad/telemetry package(s) for user 0?", default=False):
        return

    save_snapshot(adb, info, tag="pre-debloat")
    disabled = 0
    with make_progress() as progress:
        task = progress.add_task("Disabling safe bloat", total=len(found))
        for p in found:
            rc, _, _ = adb.shell(f"pm disable-user --user 0 {p['id']}", root=adb.root_mode != "none", timeout=15)
            if rc == 0:
                disabled += 1
            progress.advance(task)
    console.print(f"[ok]OK — Disabled {disabled}/{len(found)} package(s). Use Restore anytime to undo.[/ok]")


def restore_snapshot(adb: AdbClient) -> None:
    if not SNAPSHOT_DIR.exists():
        console.print("[warn]No snapshots directory found yet.[/warn]")
        return
    snaps = sorted(SNAPSHOT_DIR.glob("snapshot-*.json"), reverse=True)
    if not snaps:
        console.print("[warn]No snapshots saved yet.[/warn]")
        return
    table = Table(title="Saved Rollback Snapshots", box=box.ROUNDED, border_style="bright_cyan")
    table.add_column("#", style="key")
    table.add_column("File")
    for i, s in enumerate(snaps[:10], 1):
        table.add_row(str(i), s.name)
    console.print(table)
    raw = Prompt.ask("Select snapshot # to restore (or b to cancel)", default="1").strip().lower()
    if raw == "b" or not raw.isdigit():
        return
    idx = max(1, min(len(snaps), int(raw)))
    chosen = snaps[idx - 1]
    data = json.loads(chosen.read_text(encoding="utf-8"))
    settings = data.get("settings", {})
    with make_progress() as progress:
        task = progress.add_task("Restoring snapshot", total=len(settings) + 1)
        for key, val in settings.items():
            if val and val != "null":
                adb.shell(f"settings put global {key} {sh_quote(val)}", timeout=10)
            progress.advance(task)
        max_pp = data.get("max_phantom_processes", "")
        if max_pp and max_pp != "null":
            adb.shell(f"device_config put activity_manager max_phantom_processes {sh_quote(max_pp)}", root=adb.root_mode != "none", timeout=10)
        progress.advance(task)
    console.print(f"[ok]OK — Restored settings from {chosen.name}.[/ok]")


def push_android_script(adb: AdbClient) -> None:
    if not ANDROID_SH.exists():
        console.print(f"[err]Missing {ANDROID_SH}[/err]")
        return
    dest = "/data/local/tmp/cli-doctor.sh"
    rc, msg = adb.push(ANDROID_SH, dest)
    if rc != 0:
        console.print(f"[err]Push failed:[/err] {msg}")
        return
    adb.shell(f"chmod 755 {dest}", root=adb.root_mode != "none", timeout=10)
    console.print(f"[ok]OK — Pushed standalone script to {dest}[/ok]")
    console.print("[muted]Run on phone (MT Manager / Termux / KernelSU): su -c 'sh /data/local/tmp/cli-doctor.sh'[/muted]")


def interactive_menu(adb: AdbClient, info: DeviceInfo) -> None:
    while True:
        clear_screen()
        render_banner(info)
        menu = Table(box=box.SIMPLE, show_header=False, pad_edge=False)
        menu.add_column("Key", style="brand", width=4)
        menu.add_column("Action", style="key")
        menu.add_column("Details", style="muted")
        menu.add_row("1", "Full Device Audit", "Health verdicts: MediaStore, .nomedia, dexopt, bloat")
        menu.add_row("2", "MediaStore Doctor", "Diagnose OK/Sync/Rebuild, .nomedia, before/after diff")
        menu.add_row("3", "Timestamp Repair", "Fix drifted photo/video mtimes from filenames")
        menu.add_row("4", "Permissions & SELinux", "Fix Android/data|obb|media UID/GID + restorecon")
        menu.add_row("5", "Leftovers & Orphans", "Quarantine temp files, zero-byte, orphan app dirs")
        menu.add_row("6", "ART / Dexopt Turbo", "bg-dexopt-job / speed-profile / speed / everything")
        menu.add_row("7", "Post-Setup Optimize", "UFS fstrim, phantom-process fix, 0.5x animations")
        menu.add_row("8", "Safe HyperOS Debloat", "Curated ads/telemetry/bloat disable or restore")
        menu.add_row("9", "Snapshot & Rollback", "Save or restore settings snapshot")
        menu.add_row("P", "Push Android Script", "Copy standalone cli-doctor.sh to /data/local/tmp/")
        menu.add_row("R", "Refresh Device Info", "Re-check ADB connection and root state")
        menu.add_row("0", "Exit", "")
        console.print(Panel(menu, border_style="grey35", box=box.ROUNDED))

        try:
            choice = input("Choose option [1]: ").strip().lower() or "1"
        except (EOFError, KeyboardInterrupt):
            console.print("\n[muted]Exiting cli-doctor.[/muted]")
            break

        if choice in ("0", "q", "exit"):
            break

        try:
            console.print()
            if choice == "1":
                run_audit(adb, info)
            elif choice == "2":
                fix_mediastore(adb, info)
            elif choice == "3":
                repair_timestamps(adb)
            elif choice == "4":
                fix_permissions(adb)
            elif choice == "5":
                run_cleanup(adb)
            elif choice == "6":
                mode = Prompt.ask(
                    "Dexopt mode (b to cancel)",
                    choices=["bg", "speed-profile", "speed", "everything", "b"],
                    default="speed-profile",
                )
                if mode != "b":
                    run_dexopt(adb, mode)
            elif choice == "7":
                run_system_optimizations(adb, info)
            elif choice == "8":
                act = Prompt.ask("Action (b to cancel)", choices=["debloat", "restore", "b"], default="debloat")
                if act != "b":
                    run_debloat(adb, info, restore=(act == "restore"))
            elif choice == "9":
                act = Prompt.ask("Action (b to cancel)", choices=["save", "restore", "b"], default="save")
                if act == "save":
                    save_snapshot(adb, info, tag="manual")
                elif act == "restore":
                    restore_snapshot(adb)
            elif choice == "p":
                push_android_script(adb)
            elif choice == "r":
                info = adb.probe()
                console.print("[ok]Device info refreshed.[/ok]")
            else:
                console.print("[warn]Invalid option. Enter 0–9, P, or R.[/warn]")
        except KeyboardInterrupt:
            console.print("\n[warn]Cancelled current action — returning to menu.[/warn]")
        except Exception as ex:
            console.print(f"\n[err]Operation failed:[/err] {ex}")

        pause_return()


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="cli-doctor: Fast Android/HyperOS 4 post-restore & optimizer TUI")
    p.add_argument("--serial", help="Specific ADB device serial")
    p.add_argument("--yes", action="store_true", help="Auto-confirm safe interactive prompts")
    p.add_argument("--audit", action="store_true", help="Run full device audit")
    p.add_argument("--mediastore-fix", action="store_true", help="Run MediaStore sync & .nomedia doctor")
    p.add_argument("--timestamps", action="store_true", help="Repair filename-based timestamps")
    p.add_argument("--fix-perms", action="store_true", help="Repair Android/data|obb|media ownership")
    p.add_argument("--cleanup", action="store_true", help="Quarantine leftover/orphan items")
    p.add_argument("--dexopt", choices=["bg", "speed-profile", "speed", "everything"], help="Run ART dexopt")
    p.add_argument("--optimize", action="store_true", help="Apply fstrim + phantom-process + 0.5x animations")
    p.add_argument("--debloat", action="store_true", help="Disable safe HyperOS bloat/ads/telemetry")
    p.add_argument("--restore-debloat", action="store_true", help="Restore safe debloat packages")
    p.add_argument("--push-android", action="store_true", help="Push standalone cli-doctor.sh to device")
    p.add_argument("--all-safe", action="store_true", help="Run audit + optimize + mediastore + perms + bg-dexopt")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        adb = AdbClient(serial=args.serial)
        info = adb.probe()
    except Exception as ex:
        console.print(f"[err]Error:[/err] {ex}")
        return 1

    any_flag = any(
        [
            args.audit,
            args.mediastore_fix,
            args.timestamps,
            args.fix_perms,
            args.cleanup,
            args.dexopt,
            args.optimize,
            args.debloat,
            args.restore_debloat,
            args.push_android,
            args.all_safe,
        ]
    )
    if not any_flag:
        interactive_menu(adb, info)
        return 0

    render_banner(info)
    if args.all_safe:
        save_snapshot(adb, info, tag="all-safe")
        run_audit(adb, info)
        run_system_optimizations(adb, info, yes=args.yes)
        fix_mediastore(adb, info, yes=args.yes)
        if info.root_mode != "none":
            fix_permissions(adb, yes=args.yes)
        run_dexopt(adb, "bg", yes=args.yes)
        return 0

    if args.audit:
        run_audit(adb, info)
    if args.mediastore_fix:
        fix_mediastore(adb, info, yes=args.yes)
    if args.timestamps:
        repair_timestamps(adb, yes=args.yes)
    if args.fix_perms:
        fix_permissions(adb, yes=args.yes)
    if args.cleanup:
        run_cleanup(adb, yes=args.yes)
    if args.dexopt:
        run_dexopt(adb, args.dexopt, yes=args.yes)
    if args.optimize:
        run_system_optimizations(adb, info, yes=args.yes)
    if args.debloat:
        run_debloat(adb, info, restore=False, yes=args.yes)
    if args.restore_debloat:
        run_debloat(adb, info, restore=True, yes=args.yes)
    if args.push_android:
        push_android_script(adb)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
