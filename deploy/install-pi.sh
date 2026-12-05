#!/usr/bin/env bash
# Install or update the Instant Pot web page on a Raspberry Pi (or any
# Debian-based Linux with systemd), and start it automatically at boot.
#
# Run it from inside the cloned repo, as the normal user (not with sudo):
#
#     bash deploy/install-pi.sh            # web page on port 8080
#     PORT=8090 bash deploy/install-pi.sh  # a different port
#
# It asks for your password when a step needs sudo. It's safe to run again
# (for example after "git pull"): each step skips what's already done.
#
# What it does:
#   1. Installs git and python3-venv with apt, if they're missing.
#   2. Creates the Python virtual environment (.venv) in the repo folder.
#   3. Installs the Python packages from requirements.txt into it.
#   4. Creates the history folder ~/.local/share/instantpot-web.
#   5. Checks for the pot's local key (it never creates or changes the key).
#   6. Fills in deploy/instantpot-web.service for this user and folder,
#      installs it in systemd, and (re)starts the service.

# Stop at the first error (-e), treat unset variables as errors (-u), and fail
# a pipeline if any command in it fails (-o pipefail).
set -euo pipefail

SERVICE_NAME="instantpot-web"
PORT="${PORT:-8080}"

say()  { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# --- Checks before changing anything -----------------------------------------

# The service runs as whoever runs this script, and the pot's key lives in that
# user's home folder. Running as root would install it for root instead.
if [ "$(id -u)" -eq 0 ]; then
    fail "Run this as your normal user, without sudo: bash deploy/install-pi.sh"
fi

command -v systemctl >/dev/null || fail "systemd (systemctl) is required."
command -v apt-get   >/dev/null || fail "This script expects Raspberry Pi OS or another Debian-based system."

case "$PORT" in
    ''|*[!0-9]*) fail "PORT must be a number, got '$PORT'." ;;
esac

# The repo folder is the parent of the folder this script is in, wherever the
# repo was cloned.
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="$(id -un)"
RUN_HOME="$HOME"
DATA_DIR="$RUN_HOME/.local/share/instantpot-web"
KEY_FILE="$RUN_HOME/.config/instantpot-local/credentials.json"
TEMPLATE="$APP_DIR/deploy/$SERVICE_NAME.service"

[ -f "$APP_DIR/requirements.txt" ] || fail "Can't find requirements.txt in $APP_DIR."
[ -f "$TEMPLATE" ] || fail "Can't find $TEMPLATE."

# systemd unit paths can't contain spaces, and the sed step below uses "|".
case "$APP_DIR$RUN_HOME" in
    *[[:space:]\|]*) fail "The repo path or home folder contains a space or '|'. Clone the repo into a folder without one." ;;
esac

echo "Installing for user '$RUN_USER' from $APP_DIR (port $PORT)"

# --- 1. System packages -------------------------------------------------------

say "1/6 System packages (git, python3-venv)"
missing=()
for pkg in git python3-venv; do
    # dpkg -s prints a package's status; it fails if the package isn't installed.
    dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
done
if [ "${#missing[@]}" -gt 0 ]; then
    sudo apt-get update
    sudo apt-get install -y "${missing[@]}"
else
    echo "Already installed."
fi

# --- 2. Virtual environment ---------------------------------------------------

say "2/6 Python virtual environment"
if [ -x "$APP_DIR/.venv/bin/python" ]; then
    echo "Already exists: $APP_DIR/.venv"
else
    python3 -m venv "$APP_DIR/.venv"
    echo "Created $APP_DIR/.venv"
fi

# --- 3. Python packages ---------------------------------------------------------

say "3/6 Python packages from requirements.txt"
# Calling the venv's own pip installs into the venv without needing to
# "activate" it. Already-installed packages are skipped.
"$APP_DIR/.venv/bin/pip" install --disable-pip-version-check -r "$APP_DIR/requirements.txt"

# --- 4. History folder ------------------------------------------------------------

say "4/6 History folder"
# The service may only write to this folder (see ReadWritePaths in the unit),
# so it has to exist before the service starts.
mkdir -p "$DATA_DIR"
echo "$DATA_DIR"

# --- 5. Pot key ----------------------------------------------------------------------

say "5/6 Pot's local key"
if [ -f "$KEY_FILE" ]; then
    # Only this user may read the key: 700 on the folder, 600 on the file.
    chmod 700 "$(dirname "$KEY_FILE")"
    chmod 600 "$KEY_FILE"
    echo "Found $KEY_FILE"
else
    cat <<MSG
Not found: $KEY_FILE
The service will start, but the page will show an error until the key is there.
Copy credentials.json from the computer that paired the pot (see the README,
"Copy the pot's key"), then run:  sudo systemctl restart $SERVICE_NAME
Don't run "instantpot-local provision" here if another computer already has a
working key: pairing again replaces the key and breaks the old one.
MSG
fi

# --- 6. systemd service -----------------------------------------------------------

say "6/6 systemd service"
# Fill in the template's placeholders and install the result. "install -m 644"
# copies the file and sets it readable by everyone, writable only by root.
tmp_unit="$(mktemp)"
trap 'rm -f "$tmp_unit"' EXIT
sed -e "s|@USER@|$RUN_USER|g" \
    -e "s|@HOME@|$RUN_HOME|g" \
    -e "s|@APP_DIR@|$APP_DIR|g" \
    -e "s|@PORT@|$PORT|g" \
    "$TEMPLATE" > "$tmp_unit"
sudo install -m 644 "$tmp_unit" "/etc/systemd/system/$SERVICE_NAME.service"

sudo systemctl daemon-reload                # re-read unit files
sudo systemctl enable "$SERVICE_NAME" >/dev/null 2>&1   # start at boot
sudo systemctl restart "$SERVICE_NAME"      # start now, or reload new code

sleep 2
if systemctl is-active --quiet "$SERVICE_NAME"; then
    echo "Service is running."
else
    echo "The service didn't stay running. See the log with:"
    echo "    journalctl -u $SERVICE_NAME -n 50 --no-pager"
    exit 1
fi

cat <<MSG

Done. Open the page from a phone or computer on the same Wi-Fi:
    http://$(hostname).local:$PORT
Follow the log:      journalctl -u $SERVICE_NAME -f
Restart the service: sudo systemctl restart $SERVICE_NAME
MSG
