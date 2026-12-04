#!/bin/bash
# seedream setup for macOS, run by "Start Seedream.command".
#
# Installs seedream for this user, without admin rights. It writes only here:
#
#   ~/Library/Application Support/seedream/   the app, a private Python, logs
#   ~/Applications/seedream.app               the app to open (also added to the Dock)
#   ~/Movies/seedream/                        the videos (made when seedream starts)
#
# Every step is skipped when it is already done, so running it again from a
# newer download only updates what changed. Then it starts seedream.
#
# SEEDREAM_PYTHON_URL with SEEDREAM_PYTHON_SHA256 replaces the Python
# download, for a mirror or for testing.
#
# Keep this compatible with the bash 3.2 that ships with macOS.

set -Eeo pipefail

SOURCE="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$HOME/Library/Application Support/seedream"
APP_DIR="$HOME_DIR/app"
RUNTIME="$HOME_DIR/runtime"
PYTHON="$RUNTIME/python/bin/python3"
LOG_DIR="$HOME_DIR/logs"
BUNDLE="$HOME/Applications/seedream.app"
CONTROL="$SOURCE/scripts/seedream-mac.sh"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

# A standalone, relocatable Python (the builds uv uses), pinned and checked.
PY_RELEASE="20261201"
PY_VERSION="3.12.16"
PY_SHA256_ARM64="0e261d16dc690890b864c7e4895dd353b2b90d53177822ad3c16c5949e1417c2"
PY_SHA256_INTEL="5f511089f588c511ed3c26bbbc1de5047dcbead229d2a715160f4dd159c0180e"

# What seedream needs to run; the tests and the TypeScript sources stay behind.
APP_FILES="seedream-web.py requirements.txt src web scripts assets"

if [ -t 1 ]; then
    BOLD=$'\033[1m' DIM=$'\033[2m' GREEN=$'\033[32m' RED=$'\033[31m' RESET=$'\033[0m'
else
    BOLD="" DIM="" GREEN="" RED="" RESET=""
fi

# --- Output ----------------------------------------------------------------------

log() {
    { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >>"$LOG_DIR/setup.log"; } 2>/dev/null || true
}

say() {
    printf '%s\n' "$*"
}

note() {
    printf '      %s\n' "$*"
}

step() {
    log "step $1: $2"
    printf '\n%s[%s/4] %s%s\n' "$BOLD" "$1" "$2" "$RESET"
}

fail() {
    trap - ERR
    log "failed: $1"
    printf '\n%s%sseedream could not be set up.%s\n%s\n\n' "$RED" "$BOLD" "$RESET" "$1" >&2
    printf 'Check that you are connected to the internet, then double-click "Start Seedream" again.\n' >&2
    printf 'If it keeps happening, send the files in this folder to whoever gave you seedream:\n  %s\n\n' "$LOG_DIR" >&2
    exit 1
}

trap 'fail "A setup step stopped unexpectedly (setup-mac.sh line $LINENO)."' ERR
trap 'printf "\n\nSetup stopped. Double-click \"Start Seedream\" to start again.\n"; exit 130' INT

# Run a command with its output in a log, showing a spinner meanwhile.
spin() {
    local text="$1" output="$2" pid frames='|/-\' i=0
    shift 2
    "$@" >"$output" 2>&1 &
    pid=$!
    if [ ! -t 1 ]; then
        note "$text"
    fi
    while kill -0 "$pid" 2>/dev/null; do
        if [ -t 1 ]; then
            printf '\r      %s %s ' "${frames:$((i % 4)):1}" "$text"
        fi
        i=$((i + 1))
        sleep 0.2
    done
    if [ -t 1 ]; then
        printf '\r\033[K'
    fi
    wait "$pid"
}

ask() {
    printf '%s ' "$1"
    read -r _ || true
}

sha256() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    else
        sha256sum "$1" | awk '{print $1}'
    fi
}

# --- Steps -------------------------------------------------------------------------

check_mac() {
    if [ "$(uname -s)" != "Darwin" ]; then
        fail "This is the Mac edition of seedream. On Windows, use the Windows edition."
    fi
    local major minor
    MAC_VERSION="$(sw_vers -productVersion 2>/dev/null || echo unknown)"
    if [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = "1" ]; then
        ARCH="aarch64"
        PY_SHA256="$PY_SHA256_ARM64"
    else
        ARCH="x86_64"
        PY_SHA256="$PY_SHA256_INTEL"
        # Every Apple silicon Mac has macOS 11 or newer; Intel builds need 10.15.
        IFS=. read -r major minor _ <<<"$MAC_VERSION"
        if [ "$major" = "10" ] && [ "${minor:-0}" -lt 15 ] 2>/dev/null; then
            fail "seedream needs macOS 10.15 Catalina or newer. This Mac has macOS $MAC_VERSION."
        fi
    fi
    PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$ARCH-apple-darwin-install_only.tar.gz"
    if [ -n "${SEEDREAM_PYTHON_URL:-}" ]; then
        PY_URL="$SEEDREAM_PYTHON_URL"
        PY_SHA256="${SEEDREAM_PYTHON_SHA256:-}"
        [ -n "$PY_SHA256" ] || fail "SEEDREAM_PYTHON_URL needs SEEDREAM_PYTHON_SHA256 as well."
    fi
}

# A running seedream uses the files that are about to be replaced.
stop_running() {
    local count
    if bash "$CONTROL" alive; then
        count="$(bash "$CONTROL" jobs)"
        if [ "$count" != "0" ]; then
            say ""
            say "seedream is running and $count video(s) are still being made. Setup stops seedream"
            say "for a moment; the videos keep going at OpenRouter and are saved when it starts again."
            ask "Press Return to continue, or close this window to cancel."
        fi
        note "Stopping seedream for the update..."
    fi
    pkill -f "$BUNDLE/Contents/MacOS/" 2>/dev/null || true
    bash "$CONTROL" stop || true
}

install_app() {
    local staging="$HOME_DIR/app.partial" item
    rm -rf "$staging"
    mkdir -p "$staging"
    for item in $APP_FILES; do
        [ -e "$SOURCE/$item" ] || fail "The seedream folder is incomplete ($item is missing). Download seedream again."
        if ! cp -Rp "$SOURCE/$item" "$staging/"; then
            fail "Could not copy seedream. If your Mac asked whether Terminal may open files in this folder, click Allow, then try again."
        fi
    done
    rm -rf "$staging/web/node_modules" "$staging/web/src"
    find "$staging" -name __pycache__ -type d -prune -exec rm -rf {} +
    rm -rf "$APP_DIR"
    mv "$staging" "$APP_DIR"
    note "Done."
}

install_python() {
    if [ -x "$PYTHON" ] && [ "$(cat "$RUNTIME/.source" 2>/dev/null)" = "$PY_URL" ] &&
        "$PYTHON" -c "import ssl" >/dev/null 2>&1; then
        note "Already done."
        return
    fi
    local archive="$HOME_DIR/python.tar.gz" staging="$HOME_DIR/runtime.partial"
    rm -f "$archive"
    note "Downloading (about 25 MB)..."
    if ! curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 --progress-bar -o "$archive" "$PY_URL"; then
        rm -f "$archive"
        fail "Could not download Python."
    fi
    if [ "$(sha256 "$archive")" != "$PY_SHA256" ]; then
        rm -f "$archive"
        fail "The Python download was damaged or incomplete. Please try again."
    fi
    note "Unpacking..."
    rm -rf "$staging"
    mkdir -p "$staging"
    tar -xzf "$archive" -C "$staging" || fail "Could not unpack Python."
    rm -f "$archive"
    if ! "$staging/python/bin/python3" -c "import ssl, sqlite3, sys; print(sys.version)" \
        >"$LOG_DIR/setup-python.log" 2>&1; then
        fail "The downloaded Python does not run on this Mac. Details are in setup-python.log."
    fi
    printf '%s\n' "$PY_URL" >"$staging/.source"
    # A new Python has no add-ons yet; the next step installs them again.
    rm -rf "$RUNTIME"
    mv "$staging" "$RUNTIME"
    note "Done."
}

install_requirements() {
    local marker="$RUNTIME/.requirements" wanted
    wanted="$(sha256 "$APP_DIR/requirements.txt")"
    if [ "$(cat "$marker" 2>/dev/null)" = "$wanted" ]; then
        note "Already done."
        return
    fi
    # --only-binary: building from source would need Apple's developer tools,
    # and macOS would pop up an offer to install them.
    if spin "Installing (this takes a minute)..." "$LOG_DIR/setup-packages.log" \
        env PYTHONNOUSERSITE=1 "$PYTHON" -m pip install --disable-pip-version-check --no-warn-script-location \
        --only-binary=:all: -r "$APP_DIR/requirements.txt"; then
        printf '%s\n' "$wanted" >"$marker"
        note "Done."
    else
        log "pip install failed; see setup-packages.log"
        note "Some add-ons could not be installed. seedream still works, without thumbnails."
    fi
}

build_bundle() {
    local staging="$HOME_DIR/seedream.app" plist
    rm -rf "$staging"
    # Made here on this Mac rather than downloaded, so macOS opens it without
    # any security warning.
    if ! osacompile -s -o "$staging" "$APP_DIR/scripts/seedream-app.applescript" \
        >"$LOG_DIR/setup-app.log" 2>&1; then
        fail "Could not create the seedream app. Details are in setup-app.log."
    fi
    plist="$staging/Contents/Info.plist"
    plutil -replace CFBundleIdentifier -string "local.seedream" "$plist"
    plutil -replace CFBundleName -string "seedream" "$plist"
    plutil -replace CFBundleIconFile -string "applet" "$plist"
    # Newer macOS takes the icon from Assets.car when there is one.
    plutil -remove CFBundleIconName "$plist" >/dev/null 2>&1 || true
    rm -f "$staging/Contents/Resources/Assets.car"
    cat "$APP_DIR/assets/seedream.icns" >"$staging/Contents/Resources/applet.icns"
    # The changes above break the signature osacompile gave the app; sign it
    # again (ad hoc, which is all an app made on this Mac needs).
    if ! codesign --force --sign - "$staging" >>"$LOG_DIR/setup-app.log" 2>&1; then
        log "codesign failed; see setup-app.log"
    fi
    mkdir -p "$HOME/Applications"
    rm -rf "$BUNDLE"
    mv "$staging" "$BUNDLE"
    xattr -dr com.apple.quarantine "$BUNDLE" 2>/dev/null || true
    touch "$BUNDLE"
    "$LSREGISTER" -f "$BUNDLE" >/dev/null 2>&1 || true
    note "seedream is in the Applications folder in your home folder."
}

add_to_dock() {
    if defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "seedream.app"; then
        return
    fi
    if defaults write com.apple.dock persistent-apps -array-add \
        "<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>$BUNDLE</string><key>_CFURLStringType</key><integer>0</integer></dict></dict></dict>"; then
        killall Dock 2>/dev/null || true
        note "Added seedream to your Dock."
    fi
}

start_seedream() {
    local first_run="$1" tries=0
    say ""
    say "Starting seedream..."
    open "$BUNDLE" || fail "Could not open the seedream app."
    while [ "$tries" -lt 120 ]; do
        if bash "$CONTROL" alive; then
            log "seedream is running"
            say ""
            if [ "$first_run" = "yes" ]; then
                say "${GREEN}${BOLD}seedream is ready and open in your web browser.${RESET}"
                say ""
                say "  - First, in seedream click the menu (top right), then Settings, and paste your"
                say "    OpenRouter API key."
            else
                say "${GREEN}${BOLD}seedream is up to date and open in your web browser.${RESET}"
                say ""
            fi
            say "  - From now on, open seedream from the Dock. You can also find it with Spotlight"
            say "    (press Command-Space and type seedream)."
            say "  - seedream stays in the Dock while it runs. Click its icon to open it again; quit it"
            say "    (right-click the icon, then Quit) when you are done."
            say "  - Your videos are saved in your Movies folder, in \"seedream\"."
            say ""
            say "${DIM}You can close this window, and delete the folder you downloaded.${RESET}"
            return
        fi
        sleep 0.5
        tries=$((tries + 1))
    done
    log "seedream did not answer within 60 seconds"
    say ""
    say "seedream is taking a long time to start. If it does not open, click seedream in the Dock."
    say "If that does not work either, send the files in this folder to whoever gave you seedream:"
    say "  $LOG_DIR"
}

# --- Main --------------------------------------------------------------------------

main() {
    local first_run="no"
    if [ -t 1 ]; then
        printf '\033]0;%s\007' "seedream setup"
    fi
    say "${BOLD}Setting up seedream${RESET}"
    say "${DIM}The first time takes a few minutes and needs an internet connection.${RESET}"

    check_mac
    mkdir -p "$HOME_DIR" "$LOG_DIR" || fail "Could not create $HOME_DIR."
    log "macOS $MAC_VERSION, $ARCH, setup from $SOURCE"
    [ -d "$BUNDLE" ] || first_run="yes"
    stop_running

    step 1 "Copying seedream"
    install_app
    step 2 "Getting Python"
    install_python
    step 3 "Installing add-ons"
    install_requirements
    step 4 "Adding the seedream app"
    build_bundle
    if [ "$first_run" = "yes" ]; then
        add_to_dock
    fi
    start_seedream "$first_run"
}

# Everything runs from main, so bash has read the whole file before step 1
# replaces the installed copy of it.
main "$@"
