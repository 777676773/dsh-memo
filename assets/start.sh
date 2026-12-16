#!/bin/bash
# 启动备忘录 daemon（常驻托盘），并把 Win+M 脚本载入 UKUI KWin。
# 由 DSH 插件 dsh-memo 安装到 ~/.local/share/dsh-memo/ 后调用。
set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export MEMO_DATA_DIR="${MEMO_DATA_DIR:-$DIR}"
RUN_USER="${USER:-$(id -un)}"
mkdir -p "$MEMO_DATA_DIR"
if [ ! -f "$MEMO_DATA_DIR/icon.png" ]; then
    command -v python3 >/dev/null 2>&1 && python3 "$DIR/memod.py" --write-icon "$MEMO_DATA_DIR/icon.png" >/dev/null 2>&1 || true
fi
export DISPLAY="${DISPLAY:-:0}"
export WAYLAND_DISPLAY="${WAYLAND_DISPLAY:-wayland-0}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
export QT_QPA_PLATFORM=xcb

# 1) daemon（已运行则把窗口呼出，不重复启动）
if pgrep -u "$RUN_USER" -f "python3 $DIR/memod.py" >/dev/null 2>&1; then
    python3 "$DIR/memod.py" --show >/dev/null 2>&1 || true
else
    nohup python3 "$DIR/memod.py" --autostart >>"$MEMO_DATA_DIR/daemon.log" 2>&1 < /dev/null &
    disown 2>/dev/null || true
fi

# 2) KWin 脚本（等待 KWin 的 D-Bus 服务就绪）
for _ in $(seq 1 40); do
    loaded=$(gdbus call --session --dest org.ukui.KWin --object-path /Scripting \
        --method org.ukui.kwin.Scripting.isScriptLoaded dshmemo 2>/dev/null || true)
    case "$loaded" in
        *true*) exit 0 ;;
    esac
    if gdbus call --session --dest org.ukui.KWin --object-path /Scripting \
        --method org.ukui.kwin.Scripting.loadScript "$DIR/kwin-shortcut.js" dshmemo >/dev/null 2>&1; then
        gdbus call --session --dest org.ukui.KWin --object-path /Scripting \
            --method org.ukui.kwin.Scripting.start >/dev/null 2>&1
        exit 0
    fi
    sleep 0.5
done
exit 0
