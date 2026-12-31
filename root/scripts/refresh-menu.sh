#!/bin/bash
# Regenerate openbox right-click menu from defaults + ~/Desktop/*.desktop files

# Never publish a partially generated menu after a command fails.
set -e

MENU_DEFAULT="/defaults/menu.xml"
MENU_TARGET="/config/.config/openbox/menu.xml"
MENU_TMP="/tmp/menu.xml"

mkdir -p /config/.config/openbox
cp "$MENU_DEFAULT" "$MENU_TMP"

# The shell has already expanded each pattern in icon priority order.
resolve_icon() {
    local size path
    for size in 256x256 512x512 128x128 64x64 48x48 scalable; do
        for path in /config/proot-apps/*/usr/share/icons/hicolor/"$size"/apps/"$icon".*; do
            if [[ -e "$path" || -L "$path" ]]; then
                icon="$path"
                return
            fi
        done
    done
    for path in /usr/share/icons/hicolor/*/apps/"$icon".*; do
        if [[ -e "$path" || -L "$path" ]]; then
            icon="$path"
            return
        fi
    done
}

for desktop_file in "$HOME/Desktop/"*.desktop; do
    [[ -f "$desktop_file" ]] || continue

    # Read all three keys in one pass. The first occurrence wins, even when empty.
    unset name exec_cmd icon
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            Name=*) name=${name-${line#*=}} ;;
            Exec=*) exec_cmd=${exec_cmd-${line#*=}} ;;
            Icon=*) icon=${icon-${line#*=}} ;;
        esac
    done < <(grep -E '^(Name|Exec|Icon)=' "$desktop_file")
    # Check the process substitution, allowing grep's normal "no matches" exit.
    wait "$!" || [[ $? == 1 ]]
    [[ -n "$name" && -n "$exec_cmd" ]] || continue

    if [[ -n "$icon" && "$icon" != /* ]]; then
        resolve_icon
    fi
    [[ -n "$icon" ]] || icon="/usr/share/pixmaps/xterm-color_48x48.xpm"

    # Strip file/URL placeholders and escape XML entities.
    exec_cmd=$(echo "$exec_cmd" | sed 's/ %[fFuU]//g; s/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g')
    name=$(echo "$name" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g; s/"/\&quot;/g')
    icon=$(echo "$icon" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g; s/"/\&quot;/g')

    sed -i "/<menu id=\"root-menu\" label=\"MENU\">/a \\<item label=\"${name}\" icon=\"${icon}\"><action name=\"Execute\"><command>${exec_cmd}</command></action></item>" "$MENU_TMP"
done

if [[ -f "$MENU_TARGET" ]]; then
    cmp -s "$MENU_TMP" "$MENU_TARGET" && exit 0
    [[ $? == 1 ]] || exit 1
fi
cp "$MENU_TMP" "$MENU_TARGET"
openbox --reconfigure 2>/dev/null || true
