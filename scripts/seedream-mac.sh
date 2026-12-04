#!/bin/bash
# Starts and stops the seedream server. seedream.app and setup-mac.sh call it:
#
#   seedream-mac.sh start   start seedream (if it is not running) and wait for it
#   seedream-mac.sh stop    stop seedream
#   seedream-mac.sh alive   exit 0 if seedream answers
#   seedream-mac.sh running exit 0 if the seedream process is there (quiet: no log line)
#   seedream-mac.sh jobs    print how many videos are still being made
#   seedream-mac.sh open    open seedream in the web browser
#   seedream-mac.sh log     open the log in TextEdit
#
# Messages on stderr are shown to people as they are, so keep them plain.
# Keep this compatible with the bash 3.2 that ships with macOS.

PATH="$PATH:/usr/bin:/bin:/usr/sbin:/sbin"

HOME_DIR="$HOME/Library/Application Support/seedream"
APP_DIR="$HOME_DIR/app"
PYTHON="$HOME_DIR/runtime/python/bin/python3"
LOG_DIR="$HOME_DIR/logs"
LOG="$LOG_DIR/seedream.log"
PID_FILE="$HOME_DIR/server.pid"
VIDEOS="$HOME/Movies/seedream"
PORT="${SEEDREAM_PORT:-8754}"   # override only for testing
URL="http://127.0.0.1:$PORT/"
START_SECONDS=60

get() {
    curl -fsS --max-time 2 --noproxy '*' "$URL$1" 2>/dev/null
}

alive() {
    get healthz | grep -q '"ok"'
}

is_ours() {
    [ -n "$1" ] && ps -p "$1" -o command= 2>/dev/null | grep -q "seedream-web.py"
}

# Our server's PID: from the PID file, else whoever listens on the port.
server_pid() {
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null)"
    if ! is_ours "$pid"; then
        pid="$(lsof -nP -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | head -n 1)"
        is_ours "$pid" || pid=""
    fi
    echo "$pid"
}

start() {
    alive && return 0
    if [ ! -x "$PYTHON" ] || [ ! -f "$APP_DIR/seedream-web.py" ]; then
        echo "seedream is not set up. Double-click \"Start Seedream\" in the seedream folder you downloaded." >&2
        exit 1
    fi
    mkdir -p "$LOG_DIR" "$VIDEOS"
    if [ -f "$LOG" ]; then
        mv -f "$LOG" "$LOG_DIR/seedream-previous.log"
    fi
    cd "$APP_DIR" || exit 1
    # Everything is redirected so the caller (an AppleScript "do shell script")
    # returns at once instead of waiting for the server to exit.
    SEEDREAM_OUT_DIR="$VIDEOS" PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1 \
        nohup "$PYTHON" seedream-web.py --no-browser --port "$PORT" \
        </dev/null >"$LOG" 2>&1 &
    local pid=$! tries=0
    echo "$pid" >"$PID_FILE"
    while [ "$tries" -lt $((START_SECONDS * 4)) ]; do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$PID_FILE"
            if grep -q "cannot listen" "$LOG" 2>/dev/null; then
                echo "seedream could not start because another program is using its address ($URL). Restart your Mac and try again." >&2
            else
                echo "seedream stopped while starting. Click Show Log for details." >&2
            fi
            exit 1
        fi
        alive && return 0
        sleep 0.25
        tries=$((tries + 1))
    done
    echo "seedream did not start within $START_SECONDS seconds. Click Show Log for details." >&2
    exit 1
}

stop() {
    local pid tries=0
    pid="$(server_pid)"
    if [ -n "$pid" ]; then
        kill "$pid" 2>/dev/null
        while kill -0 "$pid" 2>/dev/null && [ "$tries" -lt 25 ]; do
            sleep 0.2
            tries=$((tries + 1))
        done
        if kill -0 "$pid" 2>/dev/null; then
            kill -9 "$pid" 2>/dev/null
        fi
    fi
    rm -f "$PID_FILE"
}

count_jobs() {
    local count
    count="$(get api/jobs | "$PYTHON" -I -c \
        'import json, sys; print(len(json.load(sys.stdin).get("jobs") or []))' 2>/dev/null)"
    echo "${count:-0}"
}

show_log() {
    if [ -s "$LOG" ]; then
        open -e "$LOG"
    elif [ -s "$LOG_DIR/seedream-previous.log" ]; then
        open -e "$LOG_DIR/seedream-previous.log"
    else
        mkdir -p "$LOG_DIR"
        open "$LOG_DIR"
    fi
}

case "$1" in
    start) start ;;
    stop) stop ;;
    alive) alive ;;
    running) [ -n "$(server_pid)" ] ;;
    jobs) count_jobs ;;
    open) open "$URL" ;;
    log) show_log ;;
    *)
        echo "usage: $0 start|stop|alive|running|jobs|open|log" >&2
        exit 2
        ;;
esac
