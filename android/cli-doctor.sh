#!/system/bin/sh
# cli-doctor.sh - Standalone POSIX/toybox sh post-restore & optimizer tool
# Target: POCO X7 Pro (rodin) / HyperOS 4 (Android 17) / KernelSU, Magisk, APatch
# Compatible with MT Manager terminal, KernelSU terminal, Termux, and adb shell.
# Safety: NEVER remounts /system|/vendor|/product rw, NEVER drops page cache,
#         NEVER modifies wfc_ims_mode or modem/RIL settings.

set -u

SNAP_DIR="/data/local/tmp/cli-doctor-snapshots"
AUTO_YES=0

# ANSI colors (crisp AMOLED-friendly palette)
C_RST='\033[0m'
C_BOLD='\033[1m'
C_CYAN='\033[1;36m'
C_GREEN='\033[1;32m'
C_YELLOW='\033[1;33m'
C_RED='\033[1;31m'
C_DIM='\033[0;37m'

# Curated safe-only HyperOS ads/telemetry/bloat list (inspired by UAD-ng & HyperOS-Optimizer)
SAFE_DEBLOAT_PKGS="
com.miui.msa.global
com.miui.systemAdSolution
com.miui.analytics
com.xiaomi.joyose
com.miui.daemon
com.miui.bugreport
com.miui.miservice
com.xiaomi.mirecycle
com.miui.yellowpage
com.miui.touchassistant
com.xiaomi.mipicks
com.xiaomi.glgm
com.mi.globalbrowser
com.miui.videoplayer
com.miui.player
com.android.dreams.basic
com.facebook.services
com.facebook.system
com.facebook.appmanager
com.google.android.feedback
com.google.android.adservices.api
com.google.android.as.oss
com.miui.hybrid
com.miui.hybrid.accessory
com.xiaomi.payment
"

is_root() {
    [ "$(id -u)" -eq 0 ]
}

need_root() {
    if ! is_root; then
        printf "${C_RED}[!] Root required.${C_RST} Run via: su -c 'sh %s'\n" "$0"
        return 1
    fi
    return 0
}

is_forbidden_path() {
    case "$1" in
        /system|/system/*|/vendor|/vendor/*|/product|/product/*|\
        /system_ext|/system_ext/*|/odm|/odm/*|/dev/block|/dev/block/*|\
        /proc|/proc/*|/sys|/sys/*)
            return 0
            ;;
    esac
    return 1
}

progress_bar() {
    _cur=$1
    _tot=$2
    _label=$3
    if [ "$_tot" -le 0 ]; then
        _pct=100
    else
        _pct=$(( _cur * 100 / _tot ))
    fi
    if [ "$_pct" -gt 100 ]; then _pct=100; fi
    _width=26
    _filled=$(( _pct * _width / 100 ))
    _empty=$(( _width - _filled ))
    _bar=""
    _i=0
    while [ "$_i" -lt "$_filled" ]; do
        _bar="${_bar}#"
        _i=$(( _i + 1 ))
    done
    _i=0
    while [ "$_i" -lt "$_empty" ]; do
        _bar="${_bar}-"
        _i=$(( _i + 1 ))
    done
    printf "\r${C_CYAN}[%s]${C_RST} %3d%% (%d/%d) %s   " "$_bar" "$_pct" "$_cur" "$_tot" "$_label"
}

progress_done() {
    printf "\n"
}

ask_yn() {
    _prompt=$1
    _default=${2:-n}
    if [ "$AUTO_YES" -eq 1 ]; then
        return 0
    fi
    if [ "$_default" = "y" ]; then
        printf "${C_YELLOW}%s [Y/n]: ${C_RST}" "$_prompt"
    else
        printf "${C_YELLOW}%s [y/N]: ${C_RST}" "$_prompt"
    fi
    read -r _ans || return 1
    [ -z "$_ans" ] && _ans="$_default"
    case "$_ans" in
        y|Y|yes|YES) return 0 ;;
        *) return 1 ;;
    esac
}

detect_root_mgr() {
    if ! is_root; then
        echo "non-root"
    elif [ -n "${KSU:-}" ] || [ -e /data/adb/ksu ] || [ -e /data/adb/ksud ]; then
        echo "KernelSU"
    elif [ -e /data/adb/ap ]; then
        echo "APatch"
    elif command -v magisk >/dev/null 2>&1 || [ -e /data/adb/magisk ]; then
        echo "Magisk"
    else
        echo "root"
    fi
}

detect_media_pkg() {
    if pm path com.google.android.providers.media.module >/dev/null 2>&1; then
        echo "com.google.android.providers.media.module"
    else
        echo "com.android.providers.media.module"
    fi
}

print_banner() {
    _model=$(getprop ro.product.marketname 2>/dev/null)
    [ -z "$_model" ] && _model=$(getprop ro.product.model 2>/dev/null)
    _dev=$(getprop ro.product.device 2>/dev/null)
    _and=$(getprop ro.build.version.release 2>/dev/null)
    _sdk=$(getprop ro.build.version.sdk 2>/dev/null)
    _os=$(getprop ro.mi.os.version.name 2>/dev/null)
    [ -z "$_os" ] && _os="Android"
    _mgr=$(detect_root_mgr)
    _free=$(df -h /data 2>/dev/null | tail -n 1 | awk '{print $4" free / "$2}')
    printf "${C_CYAN}+-----------------------------------------------------------+${C_RST}\n"
    printf "${C_CYAN}|${C_RST} ${C_BOLD}cli-doctor${C_RST}  ${C_DIM}HyperOS 4 / Android 17 Edition (POSIX sh)${C_RST}     ${C_CYAN}|${C_RST}\n"
    printf "${C_CYAN}+-----------------------------------------------------------+${C_RST}\n"
    printf "  Device  : ${C_BOLD}%s${C_RST} (%s) | Android %s (SDK %s) | %s\n" "$_model" "$_dev" "$_and" "$_sdk" "$_os"
    if is_root; then
        printf "  Root    : ${C_GREEN}%s (UID 0)${C_RST} | Storage: %s\n\n" "$_mgr" "$_free"
    else
        printf "  Root    : ${C_YELLOW}non-root (limited)${C_RST} | Storage: %s\n\n" "$_free"
    fi
}

save_snapshot() {
    mkdir -p "$SNAP_DIR" 2>/dev/null || return 1
    _ts=$(date +%Y%m%d-%H%M%S)
    _file="$SNAP_DIR/snapshot-${_ts}.conf"
    {
        echo "window_animation_scale=$(settings get global window_animation_scale 2>/dev/null)"
        echo "transition_animation_scale=$(settings get global transition_animation_scale 2>/dev/null)"
        echo "animator_duration_scale=$(settings get global animator_duration_scale 2>/dev/null)"
        echo "settings_enable_monitor_phantom_procs=$(settings get global settings_enable_monitor_phantom_procs 2>/dev/null)"
        echo "max_phantom_processes=$(device_config get activity_manager max_phantom_processes 2>/dev/null)"
    } > "$_file"
    printf "${C_GREEN}[OK]${C_RST} Snapshot saved: %s\n" "$_file"
}

restore_snapshot() {
    _latest=$(ls -1t "$SNAP_DIR"/snapshot-*.conf 2>/dev/null | head -n 1)
    if [ -z "$_latest" ]; then
        printf "${C_YELLOW}[!] No snapshots found in %s${C_RST}\n" "$SNAP_DIR"
        return 1
    fi
    printf "Restoring latest snapshot: %s\n" "$_latest"
    _n=0
    while IFS='=' read -r _k _v; do
        [ -z "$_k" ] && continue
        [ -z "$_v" ] || [ "$_v" = "null" ] && continue
        _n=$(( _n + 1 ))
        progress_bar "$_n" 5 "$_k"
        if [ "$_k" = "max_phantom_processes" ]; then
            device_config put activity_manager max_phantom_processes "$_v" 2>/dev/null
        else
            settings put global "$_k" "$_v" 2>/dev/null
        fi
    done < "$_latest"
    progress_done
    printf "${C_GREEN}[OK]${C_RST} Restored settings from %s\n" "$_latest"
}

do_audit() {
    printf "${C_CYAN}[*] Running full device audit...${C_RST}\n"
    _base="/sdcard"
    is_root && _base="/data/media/0"
    _step=0
    _tot=7
    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "Animations"
    _aw=$(settings get global window_animation_scale 2>/dev/null)
    _at=$(settings get global transition_animation_scale 2>/dev/null)
    _aa=$(settings get global animator_duration_scale 2>/dev/null)

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "Phantom processes"
    _pp=$(settings get global settings_enable_monitor_phantom_procs 2>/dev/null)
    _pm=$(device_config get activity_manager max_phantom_processes 2>/dev/null)

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "Counting disk media"
    _disk=$(find "$_base" -maxdepth 7 \( -path "$_base/Android/data" -o -path "$_base/Android/obb" -o -name '.thumbnails' -o -name 'thumbnails' -o -name '.cache' \) -prune -o -type f \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' -o -iname '*.heic' -o -iname '*.mp4' -o -iname '*.mkv' -o -iname '*.mov' \) -print 2>/dev/null | wc -l | tr -d ' ')
    [ -z "$_disk" ] && _disk=0

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "Counting MediaStore"
    _img=$(content query --uri content://media/external_primary/images/media --projection _id 2>/dev/null | grep -c '^Row:' 2>/dev/null)
    _vid=$(content query --uri content://media/external_primary/video/media --projection _id 2>/dev/null | grep -c '^Row:' 2>/dev/null)
    [ -z "$_img" ] && _img=0
    [ -z "$_vid" ] && _vid=0
    _idx=$(( _img + _vid ))

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" ".nomedia scan"
    _nm_all=$(find "$_base/DCIM" "$_base/Pictures" "$_base/Movies" "$_base/Download" -maxdepth 6 -name '.nomedia' 2>/dev/null)
    _nm_pat='(/Android/media/|/\.[^/]+/|/(thumbnails|cache|sent|private|backup|backups|stickers|statuses|telegram[^/]*|themes|miui|mihon)/)'
    _nm=$(printf "%s\n" "$_nm_all" | grep -v '^$' | grep -Eiv "$_nm_pat" | wc -l | tr -d ' ')
    _nm_kept=$(printf "%s\n" "$_nm_all" | grep -v '^$' | grep -Eic "$_nm_pat" 2>/dev/null)
    [ -z "$_nm" ] && _nm=0
    [ -z "$_nm_kept" ] && _nm_kept=0

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "MediaProvider DB"
    _mpkg=$(detect_media_pkg)
    _mdb=$(du -sh "/data/user/0/$_mpkg/databases" 2>/dev/null | awk '{print $1}')
    [ -z "$_mdb" ] && _mdb="n/a"

    _step=$(( _step + 1 )); progress_bar "$_step" "$_tot" "Dexopt stats"
    _spd=$(dumpsys package dexopt 2>/dev/null | grep -c 'status=speed' 2>/dev/null)
    [ -z "$_spd" ] && _spd=0
    progress_done

    _ms_verdict="${C_GREEN}OK — no sync or rebuild needed${C_RST}"
    _diff=$(( _disk - _idx ))
    if [ "$_disk" -ge 20 ] && [ "$_idx" -eq 0 ]; then
        _ms_verdict="${C_RED}DB REBUILD REQUIRED (index empty)${C_RST}"
    elif [ "$_nm" -gt 0 ]; then
        _ms_verdict="${C_YELLOW}SYNC RECOMMENDED ($_nm .nomedia blockers)${C_RST}"
    elif [ "$_diff" -gt 5 ] && [ "$_disk" -ge 100 ] && [ $(( _idx * 2 )) -lt "$_disk" ]; then
        _ms_verdict="${C_RED}DB REBUILD RECOMMENDED ($_diff missing)${C_RST}"
    elif [ "$_diff" -gt 5 ]; then
        _ms_verdict="${C_YELLOW}SYNC RECOMMENDED ($_diff missing)${C_RST}"
    fi

    printf "\n  MediaStore vs Disk   : %d disk | %d indexed (%d img + %d vid)\n" "$_disk" "$_idx" "$_img" "$_vid"
    printf "  MediaStore Verdict   : %b\n" "$_ms_verdict"
    printf "  .nomedia markers     : %s unexpected blocker(s) | %s intentional (kept)\n" "$_nm" "$_nm_kept"
    printf "  MediaProvider DB     : %s (%s)\n" "$_mdb" "$_mpkg"
    printf "  Animations (W/T/A)   : %s / %s / %s\n" "$_aw" "$_at" "$_aa"
    printf "  Phantom monitor      : %s (max=%s)\n" "$_pp" "$_pm"
    printf "  speed* compiled pkgs : %s\n\n" "$_spd"
}

do_mediastore() {
    printf "${C_CYAN}[*] MediaStore & MediaProvider Doctor${C_RST}\n"
    _base="/sdcard"
    is_root && _base="/data/media/0"
    _tmp="/data/local/tmp/cd-nomedia.$$"
    _nm_pat='(/Android/media/|/\.[^/]+/|/(thumbnails|cache|sent|private|backup|backups|stickers|statuses|telegram[^/]*|themes|miui|mihon)/)'
    find "$_base/DCIM" "$_base/Pictures" "$_base/Movies" "$_base/Download" -maxdepth 6 -name '.nomedia' 2>/dev/null | grep -Eiv "$_nm_pat" > "$_tmp"
    _cnt=$(wc -l < "$_tmp" | tr -d ' ')
    if [ "$_cnt" -gt 0 ]; then
        printf "${C_YELLOW}[!] Found %d unexpected .nomedia blocker(s) (intentional .thumbnails/Sent/Private/Telegram kept):${C_RST}\n" "$_cnt"
        head -n 15 "$_tmp"
        if [ "$AUTO_YES" -eq 0 ] && ask_yn "Disable these unexpected .nomedia markers (reversible rename)?" "n"; then
            _i=0
            while IFS= read -r _m; do
                [ -z "$_m" ] && continue
                _i=$(( _i + 1 ))
                _dir=$(dirname "$_m")
                mv -n -- "$_m" "$_dir/.cd-nomedia-disabled" 2>/dev/null
                progress_bar "$_i" "$_cnt" "Disabling .nomedia"
            done < "$_tmp"
            progress_done
        fi
    fi
    rm -f "$_tmp"

    progress_bar 1 2 "Scanning external_primary"
    content call --uri content://media --method scan_volume --arg external_primary >/dev/null 2>&1
    progress_bar 2 2 "Sending mount broadcast"
    am broadcast -a android.intent.action.MEDIA_MOUNTED -d file:///sdcard >/dev/null 2>&1
    progress_done
    printf "${C_GREEN}[OK]${C_RST} MediaStore rescan triggered.\n"

    if is_root && [ "$AUTO_YES" -eq 0 ] && ask_yn "Clear stuck MediaProvider DB cache and rebuild? (photos are NOT deleted)" "n"; then
        _mpkg=$(detect_media_pkg)
        progress_bar 1 3 "Stopping $_mpkg"
        am force-stop "$_mpkg" 2>/dev/null
        progress_bar 2 3 "Clearing index cache"
        pm clear --user 0 "$_mpkg" >/dev/null 2>&1
        restorecon -RF "/data/data/$_mpkg" 2>/dev/null
        progress_bar 3 3 "Re-triggering scan_volume"
        content call --uri content://media --method scan_volume --arg external_primary >/dev/null 2>&1
        progress_done
        printf "${C_GREEN}[OK]${C_RST} Rebuild started. Allow 1-3 minutes for Gallery/Photo Picker.\n"
    fi
}

do_perms() {
    need_root || return 1
    printf "${C_CYAN}[*] Auditing Android/data, Android/obb, Android/media ownership...${C_RST}\n"
    _uid_file="/data/local/tmp/cd-uids.$$"
    _fix_file="/data/local/tmp/cd-fix.$$"
    pm list packages -U --user 0 2>/dev/null | sed 's/package://;s/ uid:/|/' > "$_uid_file"
    : > "$_fix_file"

    for _pair in "/data/media/0/Android/data|1078|0" "/data/media/0/Android/obb|1079|0" "/data/media/0/Android/media|1023|1"; do
        _base=$(echo "$_pair" | cut -d'|' -f1)
        _egid=$(echo "$_pair" | cut -d'|' -f2)
        _ismed=$(echo "$_pair" | cut -d'|' -f3)
        [ -d "$_base" ] || continue
        for _d in "$_base"/*; do
            [ -e "$_d" ] || continue
            _pkg=$(basename "$_d")
            _euid=$(grep "^${_pkg}|" "$_uid_file" 2>/dev/null | head -n 1 | cut -d'|' -f2)
            [ -z "$_euid" ] && continue
            [ "$_ismed" = "1" ] && _euid=1023
            _stat=$(stat -c '%u|%g' "$_d" 2>/dev/null)
            _cu=$(echo "$_stat" | cut -d'|' -f1)
            _cg=$(echo "$_stat" | cut -d'|' -f2)
            if { [ "$_ismed" = "0" ] && [ "$_cu" != "$_euid" ]; } || { [ "$_cg" != "$_egid" ] && [ "$_cg" != "$_euid" ]; }; then
                echo "${_d}|${_euid}|${_egid}|${_cu}:${_cg}" >> "$_fix_file"
            fi
        done
    done

    _cnt=$(wc -l < "$_fix_file" | tr -d ' ')
    if [ "$_cnt" -eq 0 ]; then
        rm -f "$_uid_file" "$_fix_file"
        printf "${C_GREEN}[OK]${C_RST} All app storage folders have healthy ownership.\n"
        return 0
    fi
    printf "${C_YELLOW}[!] Found %d ownership mismatch(es).${C_RST}\n" "$_cnt"
    head -n 12 "$_fix_file"
    if ask_yn "Fix ownership + restorecon on $_cnt folder(s)?" "y"; then
        _i=0
        while IFS='|' read -r _p _u _g _old; do
            [ -z "$_p" ] && continue
            _i=$(( _i + 1 ))
            is_forbidden_path "$_p" && continue
            chown -R "${_u}:${_g}" "$_p" 2>/dev/null
            restorecon -RF "$_p" 2>/dev/null
            progress_bar "$_i" "$_cnt" "$(basename "$_p")"
        done < "$_fix_file"
        progress_done
        printf "${C_GREEN}[OK]${C_RST} Ownership repair finished.\n"
    fi
    rm -f "$_uid_file" "$_fix_file"
}

do_cleanup() {
    printf "${C_CYAN}[*] Scanning leftovers & orphan app folders...${C_RST}\n"
    _base="/sdcard"
    is_root && _base="/data/media/0"
    _list="/data/local/tmp/cd-clean.$$"
    : > "$_list"
    find "$_base" -maxdepth 4 \( -path "$_base/Android/data" -o -path "$_base/Android/obb" -o -name '.thumbnails' -o -name 'thumbnails' -o -name '.cache' -o -name '.transforms' -o -name '.picker_transcoded' \) -prune -o \( -type f \( -name '*.tmp' -o -name '*.partial' -o -name '*.crdownload' \) -o -type d -name '.fenrir-*' \) -print 2>/dev/null | grep -v '\.cd-quarantined$' >> "$_list"
    find "$_base/DCIM" "$_base/Pictures" "$_base/Movies" "$_base/Download" -maxdepth 4 \( -name '.thumbnails' -o -name 'thumbnails' -o -name '.cache' \) -prune -o -type f -size 0 ! -name '.nomedia' -print 2>/dev/null >> "$_list"

    if is_root; then
        _inst="/data/local/tmp/cd-inst.$$"
        pm list packages --user 0 2>/dev/null | sed 's/package://' > "$_inst"
        for _obase in /data/media/0/Android/data /data/media/0/Android/obb /data/media/0/Android/media; do
            [ -d "$_obase" ] || continue
            for _d in "$_obase"/*; do
                [ -e "$_d" ] || continue
                _pkg=$(basename "$_d")
                case "$_pkg" in *.*) ;; *) continue ;; esac
                if ! grep -Fx "$_pkg" "$_inst" >/dev/null 2>&1; then
                    echo "$_d" >> "$_list"
                fi
            done
        done
        rm -f "$_inst"
    fi

    _cnt=$(wc -l < "$_list" | tr -d ' ')
    if [ "$_cnt" -eq 0 ]; then
        rm -f "$_list"
        printf "${C_GREEN}[OK]${C_RST} No leftovers or orphan app folders found (.nomedia/.thumbnails/.tmp skipped).\n"
        return 0
    fi
    printf "${C_YELLOW}[!] Found %d cleanup candidate(s) (with sizes):${C_RST}\n" "$_cnt"
    _idx=0
    while IFS= read -r _item; do
        [ -z "$_item" ] && continue
        _idx=$(( _idx + 1 ))
        _sz=$(du -sh "$_item" 2>/dev/null | awk '{print $1}')
        [ -z "$_sz" ] && _sz="0"
        printf "  %2d) %-8s %s\n" "$_idx" "$_sz" "$_item"
    done < "$_list"
    if [ "$AUTO_YES" -eq 0 ] && ask_yn "Quarantine these $_cnt item(s) (.cd-quarantined rename, nothing deleted)?" "n"; then
        _i=0
        while IFS= read -r _item; do
            [ -z "$_item" ] && continue
            _i=$(( _i + 1 ))
            is_forbidden_path "$_item" && continue
            _par=$(dirname "$_item")
            _bn=$(basename "$_item")
            mv -n -- "$_item" "$_par/.${_bn}.cd-quarantined" 2>/dev/null
            progress_bar "$_i" "$_cnt" "$_bn"
        done < "$_list"
        progress_done
        printf "${C_GREEN}[OK]${C_RST} Quarantine finished.\n"
    fi
    rm -f "$_list"
}

do_dexopt() {
    _mode=${1:-speed-profile}
    printf "${C_CYAN}[*] ART / Dexopt (%s)${C_RST}\n" "$_mode"
    if [ "$_mode" = "bg" ]; then
        progress_bar 1 2 "Running bg-dexopt-job..."
        cmd package bg-dexopt-job >/dev/null 2>&1
        progress_bar 2 2 "Done"
        progress_done
        printf "${C_GREEN}[OK]${C_RST} bg-dexopt-job complete.\n"
        return 0
    fi
    _list="/data/local/tmp/cd-pkgs.$$"
    if [ "$_mode" = "speed" ]; then
        pm list packages -3 --user 0 2>/dev/null | sed 's/package://' | sort > "$_list"
    else
        pm list packages --user 0 2>/dev/null | sed 's/package://' | sort > "$_list"
    fi
    _tot=$(wc -l < "$_list" | tr -d ' ')
    if [ "$_tot" -eq 0 ]; then
        rm -f "$_list"
        printf "${C_YELLOW}[!] No packages found.${C_RST}\n"
        return 1
    fi
    ask_yn "Compile $_tot package(s) with mode '$_mode'?" "y" || { rm -f "$_list"; return 0; }
    _i=0
    _ok=0
    while IFS= read -r _p; do
        [ -z "$_p" ] && continue
        _i=$(( _i + 1 ))
        progress_bar "$_i" "$_tot" "$_p"
        if cmd package compile -m "$_mode" -f "$_p" >/dev/null 2>&1; then
            _ok=$(( _ok + 1 ))
        fi
    done < "$_list"
    progress_done
    rm -f "$_list"
    printf "${C_GREEN}[OK]${C_RST} Compiled %d/%d packages (%s).\n" "$_ok" "$_tot" "$_mode"
}

do_optimize() {
    save_snapshot
    ask_yn "Apply UFS fstrim, phantom-process fix, and 0.5x animations?" "y" || return 0
    progress_bar 1 3 "Running UFS fstrim"
    sm fstrim >/dev/null 2>&1
    progress_bar 2 3 "Disabling phantom monitor"
    settings put global settings_enable_monitor_phantom_procs false 2>/dev/null
    device_config put activity_manager max_phantom_processes 2147483647 2>/dev/null
    progress_bar 3 3 "Setting 0.5x animations"
    settings put global window_animation_scale 0.5 2>/dev/null
    settings put global transition_animation_scale 0.5 2>/dev/null
    settings put global animator_duration_scale 0.5 2>/dev/null
    progress_done
    printf "${C_GREEN}[OK]${C_RST} Post-setup optimizations applied.\n"
}

do_debloat() {
    _restore=${1:-0}
    _inst="/data/local/tmp/cd-inst.$$"
    pm list packages --user 0 2>/dev/null | sed 's/package://' > "$_inst"
    _tot=$(echo "$SAFE_DEBLOAT_PKGS" | grep -c '[a-z]' | tr -d ' ')
    _i=0
    _done=0
    if [ "$_restore" = "1" ]; then
        ask_yn "Restore all safe-debloat packages?" "y" || { rm -f "$_inst"; return 0; }
        for _p in $SAFE_DEBLOAT_PKGS; do
            _i=$(( _i + 1 ))
            progress_bar "$_i" "$_tot" "$_p"
            cmd package install-existing --user 0 "$_p" >/dev/null 2>&1
            pm enable --user 0 "$_p" >/dev/null 2>&1 && _done=$(( _done + 1 ))
        done
        progress_done
        rm -f "$_inst"
        printf "${C_GREEN}[OK]${C_RST} Restore pass finished (%d processed).\n" "$_done"
        return 0
    fi

    save_snapshot
    ask_yn "Disable safe HyperOS ads/telemetry/bloat packages for user 0?" "n" || { rm -f "$_inst"; return 0; }
    for _p in $SAFE_DEBLOAT_PKGS; do
        _i=$(( _i + 1 ))
        progress_bar "$_i" "$_tot" "$_p"
        if grep -Fx "$_p" "$_inst" >/dev/null 2>&1; then
            pm disable-user --user 0 "$_p" >/dev/null 2>&1 && _done=$(( _done + 1 ))
        fi
    done
    progress_done
    rm -f "$_inst"
    printf "${C_GREEN}[OK]${C_RST} Disabled %d safe bloat package(s).\n" "$_done"
}

menu_loop() {
    while true; do
        clear 2>/dev/null
        print_banner
        printf "  ${C_CYAN}1)${C_RST} Full Device Audit\n"
        printf "  ${C_CYAN}2)${C_RST} MediaStore & MediaProvider Doctor\n"
        printf "  ${C_CYAN}3)${C_RST} Permissions, UID/GID & SELinux Repair (root)\n"
        printf "  ${C_CYAN}4)${C_RST} Leftovers & Orphan Cleaner (quarantine)\n"
        printf "  ${C_CYAN}5)${C_RST} ART / Dexopt Turbo (bg / speed-profile / speed / everything)\n"
        printf "  ${C_CYAN}6)${C_RST} Post-Setup Optimize (fstrim, phantom fix, 0.5x animations)\n"
        printf "  ${C_CYAN}7)${C_RST} Safe HyperOS Debloat (disable)\n"
        printf "  ${C_CYAN}8)${C_RST} Restore Safe Debloat Packages\n"
        printf "  ${C_CYAN}9)${C_RST} Save / Restore Settings Snapshot\n"
        printf "  ${C_CYAN}0)${C_RST} Exit\n\n"
        printf "${C_BOLD}Select option: ${C_RST}"
        read -r _opt || exit 0
        case "$_opt" in
            1) do_audit ;;
            2) do_mediastore ;;
            3) do_perms ;;
            4) do_cleanup ;;
            5)
                printf "Mode [bg / speed-profile / speed / everything] (default speed-profile): "
                read -r _m
                [ -z "$_m" ] && _m="speed-profile"
                do_dexopt "$_m"
                ;;
            6) do_optimize ;;
            7) do_debloat 0 ;;
            8) do_debloat 1 ;;
            9)
                printf "Action [save / restore] (default save): "
                read -r _sa
                if [ "$_sa" = "restore" ]; then restore_snapshot; else save_snapshot; fi
                ;;
            0|q|Q) exit 0 ;;
            *) printf "${C_YELLOW}Invalid option.${C_RST}\n" ;;
        esac
        printf "\n${C_DIM}Press Enter to continue...${C_RST}"
        read -r _dummy || exit 0
    done
}

# Parse CLI flags
_mode_flag=""
_dex_mode="speed-profile"
while [ $# -gt 0 ]; do
    case "$1" in
        --yes|-y) AUTO_YES=1 ;;
        --audit) _mode_flag="audit" ;;
        --mediastore) _mode_flag="mediastore" ;;
        --perms) _mode_flag="perms" ;;
        --cleanup) _mode_flag="cleanup" ;;
        --optimize) _mode_flag="optimize" ;;
        --debloat) _mode_flag="debloat" ;;
        --restore-debloat) _mode_flag="restore-debloat" ;;
        --dexopt)
            _mode_flag="dexopt"
            shift
            [ $# -gt 0 ] && _dex_mode="$1"
            ;;
        --all-safe) _mode_flag="all-safe" ;;
        --help|-h)
            echo "Usage: cli-doctor.sh [--yes] [--audit|--mediastore|--perms|--cleanup|--optimize|--debloat|--restore-debloat|--dexopt bg|speed-profile|speed|everything|--all-safe]"
            exit 0
            ;;
    esac
    shift
done

if [ -z "$_mode_flag" ]; then
    menu_loop
    exit 0
fi

print_banner
case "$_mode_flag" in
    audit) do_audit ;;
    mediastore) do_mediastore ;;
    perms) do_perms ;;
    cleanup) do_cleanup ;;
    optimize) do_optimize ;;
    debloat) do_debloat 0 ;;
    restore-debloat) do_debloat 1 ;;
    dexopt) do_dexopt "$_dex_mode" ;;
    all-safe)
        save_snapshot
        do_audit
        do_optimize
        do_mediastore
        is_root && do_perms
        do_dexopt bg
        ;;
esac
