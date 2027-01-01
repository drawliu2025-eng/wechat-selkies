#!/bin/bash
# Regenerate openbox right-click menu from defaults + ~/Desktop/*.desktop files

# Never publish a partially generated menu after a command fails.
set -euo pipefail
shopt -s nullglob
# Keep & literal in ${var//pat/rep} on Bash 5.2+ as well as older Bash releases.
shopt -u patsub_replacement 2>/dev/null || true

MENU_DEFAULT="/defaults/menu.xml"
MENU_TARGET="/config/.config/openbox/menu.xml"
MENU_TMP="/tmp/menu.xml"
ROOT_MENU_MARKER='<menu id="root-menu" label="MENU">'
DQ='"'

mkdir -p /config/.config/openbox

# The shell has already expanded each pattern in icon priority order.
resolve_icon() {
    local size path
    for size in 256x256 512x512 128x128 64x64 48x48 scalable; do
        for path in /config/proot-apps/*/usr/share/icons/hicolor/"$size"/apps/"$icon".*; do
            if [[ -e "$path" || -L "$path" ]]; then
                icon="$path"
                return 0
            fi
        done
    done
    for path in /usr/share/icons/hicolor/*/apps/"$icon".*; do
        if [[ -e "$path" || -L "$path" ]]; then
            icon="$path"
            return 0
        fi
    done
    return 0
}

escape_xml() {
    REPLY="$1"
    case "$REPLY" in *'&'*) REPLY="${REPLY//&/&amp;}" ;; esac
    case "$REPLY" in *'<'*) REPLY="${REPLY//</&lt;}" ;; esac
    case "$REPLY" in *'>'*) REPLY="${REPLY//>/&gt;}" ;; esac
    if [ "${2:-}" = "attr" ]; then
        case "$REPLY" in *"$DQ"*) REPLY="${REPLY//"$DQ"/&quot;}" ;; esac
    fi
}

items=""
for desktop_file in "$HOME/Desktop/"*.desktop; do
    [ -f "$desktop_file" ] || continue

    # Read all three keys in one pass without spawning grep or process substitution.
    # The first occurrence wins, even when empty.
    unset name exec_cmd icon
    exec 3< "$desktop_file"
    while IFS= read -r line <&3 || [ -n "${line:-}" ]; do
        case "$line" in
            Name=*) name=${name-${line#*=}} ;;
            Exec=*) exec_cmd=${exec_cmd-${line#*=}} ;;
            Icon=*) icon=${icon-${line#*=}} ;;
        esac
    done
    exec 3<&-
    [ -n "${name:-}" ] && [ -n "${exec_cmd:-}" ] || continue

    icon="${icon:-}"
    if [ -n "$icon" ] && [[ "$icon" != /* ]]; then
        resolve_icon
    fi
    [ -n "$icon" ] || icon="/usr/share/pixmaps/xterm-color_48x48.xpm"

    # Strip file/URL placeholders and escape XML entities without spawning sed or echo.
    case "$exec_cmd" in *" %"[fFuU]*) exec_cmd="${exec_cmd// %[fFuU]/}" ;; esac
    escape_xml "$exec_cmd"
    exec_cmd="$REPLY"
    escape_xml "$name" attr
    name="$REPLY"
    escape_xml "$icon" attr
    icon="$REPLY"

    # Prepend so later desktop files appear above earlier ones, matching sed insert-after order.
    items="<item label=\"${name}\" icon=\"${icon}\"><action name=\"Execute\"><command>${exec_cmd}</command></action></item>"$'\n'"${items}"
done

write_menu() {
    local line=""
    while IFS= read -r line; do
        printf '%s\n' "$line"
        if [[ "$line" == *"$ROOT_MENU_MARKER"* && -n "$items" ]]; then
            printf '%s' "$items"
        fi
    done
    if [ -n "$line" ]; then
        printf '%s' "$line"
        if [[ "$line" == *"$ROOT_MENU_MARKER"* && -n "$items" ]]; then
            printf '\n%s' "$items"
        fi
    fi
}

write_menu < "$MENU_DEFAULT" > "$MENU_TMP"

if [ -f "$MENU_TARGET" ]; then
    cmp_rc=0
    cmp -s "$MENU_TMP" "$MENU_TARGET" || cmp_rc=$?
    if [ "$cmp_rc" -eq 0 ]; then
        exit 0
    elif [ "$cmp_rc" -ne 1 ]; then
        exit "$cmp_rc"
    fi
fi
cp "$MENU_TMP" "$MENU_TARGET"
openbox --reconfigure 2>/dev/null || true
