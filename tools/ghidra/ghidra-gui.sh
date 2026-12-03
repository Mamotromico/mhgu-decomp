#!/usr/bin/env bash
# Launch Ghidra's GUI from inside the devcontainer.
#
# Two access modes:
#   1. noVNC (default, cross-platform):
#        ./ghidra-gui.sh vnc
#        then open, in a browser:
#        http://localhost:6080/vnc.html?autoconnect=1&resize=scale
#        Set GHIDRA_VNC_GEOMETRY (default 1920x1080) to match your browser
#        window; resize=scale fits that screen to the tab.
#   2. X11 (Linux host only — requires the X socket + DISPLAY configured in
#        docker-compose.override.yml):
#        ./ghidra-gui.sh x11
set -euo pipefail

GHIDRA_HOME="${GHIDRA_HOME:-/opt/ghidra}"

mode="${1:-vnc}"

case "$mode" in
  x11)
    # If the host's X socket dir is mounted at /tmp/.X11-host, connect to it
    # directly instead of through VS Code's X relay (DISPLAY=:2), which is
    # slow enough to freeze the host desktop during menu pointer grabs.
    # Exposed as :9 to stay clear of the relay (:2) and Xvfb (:1).
    host_n="${HOST_DISPLAY:-:0}"; host_n="${host_n#*:}"; host_n="${host_n%%.*}"
    if [ -S "/tmp/.X11-host/X${host_n}" ]; then
      mkdir -p /tmp/.X11-unix
      ln -sfn "/tmp/.X11-host/X${host_n}" /tmp/.X11-unix/X9
      export DISPLAY=:9
    fi
    echo "ghidra-gui: using DISPLAY=${DISPLAY}" >&2
    # MIT-SHM needs the container to share the host's IPC namespace
    # (ipc: host in docker-compose.override.yml). Without it the host X server
    # can't see Java's shared memory and windows paint blank grey; fall back
    # to the slow socket path with GHIDRA_NO_MITSHM=1 in that case.
    if [ "${GHIDRA_NO_MITSHM:-0}" = 1 ]; then
      export NO_J2D_MITSHM=1 NO_AWT_MITSHM=1
    fi
    # Java mishandles reparenting WMs like KWin under XWayland: the main
    # window stays blank until something forces a repaint.
    export _JAVA_AWT_WM_NONREPARENTING=1
    exec "${GHIDRA_HOME}/ghidraRun"
    ;;

  vnc)
    # Virtual framebuffer + VNC + noVNC, then Ghidra on the virtual display.
    # VS Code Dev Containers forwards the host's Wayland socket via
    # WAYLAND_DISPLAY; x11vnc sees it and refuses to start, so drop it here.
    unset WAYLAND_DISPLAY
    export XDG_SESSION_TYPE=x11
    Xvfb :1 -screen 0 "${GHIDRA_VNC_GEOMETRY:-1920x1080}x24" &
    for _ in $(seq 50); do [ -e /tmp/.X11-unix/X1 ] && break; sleep 0.1; done
    # Pin the port: by default x11vnc silently falls back to 5901+ if 5900 is
    # taken, which leaves websockify pointing at nothing.
    x11vnc -display :1 -rfbport 5900 -forever -nopw -shared -quiet &
    websockify --web /usr/share/novnc/ 6080 localhost:5900 &
    DISPLAY=:1 exec "${GHIDRA_HOME}/ghidraRun"
    ;;

  *)
    echo "usage: $0 [vnc|x11]" >&2
    exit 2
    ;;
esac
