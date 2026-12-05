# Instant Pot web control

A small web page for controlling a 2018 **Instant Pot Smart WiFi** from any
phone or computer on your home Wi-Fi, without the discontinued cloud app.

It runs on a Windows PC or a Raspberry Pi and uses the
[`instantpot-local`](https://github.com/gkfabs/InstantPot) library (by gkfabs) to talk to the pot directly over your
local network.

What the page does:

- Shows live status: state, preset, lid, pressure, temperatures, timers,
  cook, keep-warm and delay times, error code, and whether the keypad is muted.
  It refreshes every 3 seconds.
- Has **Stop / Cancel** and **Mute / Unmute** buttons.
- Starts a cooking preset with a cook time. Every start goes through a
  confirmation dialog that reminds you to check the liquid, the lid and the steam release.
- Schedules a start for later, either **Start in** a set time (with +30 min,
  +1 h and +2 h buttons) or **Ready by** a time of day. The pot's clock
  doesn't need to be set (see [Scheduled starts](#scheduled-starts)).
- Keeps a history (SQLite) of commands sent and status changes, viewable on
  the page.
- Finds the pot by discovery at startup, and finds it again if its IP changes.

It deliberately leaves out the library's `close-wifi`, `raw` and `script`
commands. It never displays, logs or stores the pot's MAC address, serial
number, Secret Key, Wi-Fi password, token or local key.

> **Safety:** this controls a pressure cooker. Only start a program when the
> pot has enough liquid, the lid is locked, and someone is around. The page
> has no login: anyone on your Wi-Fi who can open it can control the pot.
> **Never forward port 8080 on your router.** To use it away from home, see
> [Use it away from home](#use-it-away-from-home).

## 1. Set up the pot (once)

The pot must stay **cut off from the internet**. If it reaches the internet it
can switch to a "registered" mode. In that mode it rejects the local key with
`protocol 3 key agreement rejected: ERROR`. The only way back is a factory
reset and provisioning again.

1. **Block the pot's internet access on your router before the reset.** Use a
   per-device internet block, such as a parental-controls block or an
   all-day time limit for the pot. Keep it blocked permanently: a gap of even
   a few minutes can let it re-register. Local TCP 6444 and UDP 6445 between
   the pot and your PC or Pi must still work, so don't use "client isolation"
   or a guest network for the pot; on many routers those block local traffic
   too.
2. **Factory reset:** with the pot in standby, hold the `Pressure Level`
   button (the one with the Wi-Fi symbol) for **at least 10 seconds**. Wait for
   an `Instant_Pot_…` Wi-Fi network to appear.
3. **Provision:** install this app first (section 2), because it also installs
   the `instantpot-local` command. Then connect the PC or Pi to the `Instant_Pot_…` network and run
   the following command. It asks for your Wi-Fi password without showing it,
   and saves a local key.
   ```
   instantpot-local provision --ssid "<your home Wi-Fi name>"
   ```
4. Reconnect the PC or Pi to your home Wi-Fi. Check that it works:
   ```
   instantpot-local discover
   instantpot-local status --host <pot IP>
   ```

Run `provision` as the **same user account** that will run the web server,
because the key is saved in that user's profile:
`%USERPROFILE%\.config\instantpot-local\credentials.json` on Windows, or
`~/.config/instantpot-local/credentials.json` on Linux. On Linux, if
`XDG_CONFIG_HOME` is set, it goes under that folder instead.

## 2. Run the web server

### Windows (PowerShell)

You need Python 3.10 or newer and Git, because pip downloads the
`instantpot-local` library from GitHub.

```powershell
cd C:\path\to\instantpot\web
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m potweb
```

Open `http://localhost:8080` on the PC. On a phone, open
`http://<PC's IP>:8080`; `ipconfig` shows the PC's IP.

If the phone can't load the page, Windows Firewall is probably blocking it.
Mark your home Wi-Fi as a **Private** network, or allow Python on private
networks when Windows asks.

### Raspberry Pi (always on)

A Pi is the best host: it stays on, so scheduled starts aren't missed. These
steps were tested on Raspberry Pi OS (Debian 13 "trixie") on a Pi 4.

1. **Flash the SD card** with [Raspberry Pi Imager](https://www.raspberrypi.com/software/).
   Choose Raspberry Pi OS (64-bit); Lite is enough. In the customisation
   settings, set a hostname, a username and password, your home Wi-Fi (the
   same network as the pot, not a guest network), and turn on SSH.
2. **Connect to the Pi** from your computer. Windows PowerShell, macOS and
   Linux all have `ssh` built in:
   ```
   ssh <username>@<hostname>.local
   ```
3. **Clone this repository** on the Pi:
   ```bash
   sudo apt update && sudo apt install -y git
   git clone https://github.com/jeetturakhia/instantpot-smart-wifi-web.git ~/instantpot/web
   cd ~/instantpot/web
   ```
4. **Run the install script** as your normal user (not with `sudo`; it asks
   for your password when it needs it):
   ```bash
   bash deploy/install-pi.sh
   ```
   It installs `python3-venv`, creates `.venv`, installs the Python packages,
   creates the history folder, fills in
   [`deploy/instantpot-web.service`](deploy/instantpot-web.service) with your
   username and folder, and starts the service at boot. It's safe to run
   again. To use another port: `PORT=8090 bash deploy/install-pi.sh`.
5. **Give the Pi the pot's key.** If the pot was already paired from another
   computer, copy the key (see
   [Copy the pot's key to another computer](#copy-the-pots-key-to-another-computer)).
   If this is the first pairing, run `provision` on the Pi as in section 1,
   using `~/instantpot/web/.venv/bin/instantpot-local`.
6. **Check it:**
   ```bash
   ~/instantpot/web/.venv/bin/instantpot-local status --host <pot IP>
   sudo systemctl restart instantpot-web
   ```
   Then open `http://<hostname>.local:8080` on a phone on the same Wi-Fi. If
   `.local` names don't work on your phone, use the Pi's IP address instead
   (`hostname -I` on the Pi shows it).

Useful commands:

```bash
sudo systemctl status instantpot-web    # is it running?
journalctl -u instantpot-web -f         # follow the log (Ctrl+C to stop)
sudo systemctl restart instantpot-web   # restart it
```

`requirements.txt` pins `instantpot-local` to the commit of
[gkfabs/InstantPot](https://github.com/gkfabs/InstantPot) this app was tested
with. If you already have a local checkout of that library, remove its line
from `requirements.txt` and run `pip install path/to/InstantPot` instead.

### Options

| Option | Meaning |
| --- | --- |
| `--host IP` | Use this pot IP instead of discovering it |
| `--port 8080` | Web port |
| `--bind 0.0.0.0` | Listen address. Use `127.0.0.1` to allow only this computer |
| `--poll 3` | Seconds between status checks |
| `--credentials PATH` | A `credentials.json` stored somewhere other than the default |
| `--data-dir PATH` | Where the history database goes. Default: `%LOCALAPPDATA%\instantpot-web` on Windows, `~/.local/share/instantpot-web` on the Pi |
| `--stub` | Fake pot for trying the page without hardware |

The database keeps 30 days of history. Status samples are saved when
something changes, and at least once a minute otherwise.

## Copy the pot's key to another computer

The pot accepts one local key at a time. To move the server to another
computer (for example from a PC to a Pi), copy the existing
`credentials.json`.

> **Never run `provision` (or anything with `--ssid`) on the second
> computer.** Pairing again gives the pot a new key, and the copy on the
> first computer stops working.

From Windows PowerShell on the computer that paired the pot:

```powershell
ssh <username>@<hostname>.local "mkdir -p ~/.config/instantpot-local && chmod 700 ~/.config/instantpot-local"
scp "$env:USERPROFILE\.config\instantpot-local\credentials.json" <username>@<hostname>.local:.config/instantpot-local/
ssh -t <username>@<hostname>.local "chmod 600 ~/.config/instantpot-local/credentials.json && sudo systemctl restart instantpot-web"
```

- If `scp` says access is denied, the key folder was probably created from an
  administrator window. Open PowerShell with **Run as administrator** and run
  the `scp` line again.
- The key gives control of the pot. Don't email it, put it in a cloud
  folder, or commit it (`.gitignore` already excludes `credentials*.json`).
- Run the server on **one computer at a time**. Two servers would both poll
  the pot and could both send a scheduled start.

## Use it away from home

The page has no login, so **never forward port 8080 on your router**: anyone
on the internet who found it could start a pressure cooker.

Use [Tailscale](https://tailscale.com/download) (free for personal use)
instead. It creates a private network between your own devices, with no
router changes:

1. Install Tailscale on the Pi ([Linux instructions](https://tailscale.com/download/linux))
   and sign in with `sudo tailscale up`.
2. Install the Tailscale app on your phone and sign in to the same account.
3. With Tailscale on, open `http://<hostname>:8080` (this needs MagicDNS,
   which is on by default) or `http://<Pi's Tailscale IP>:8080` from anywhere.

**Starting a cook remotely:** the page can't tell whether there's enough
liquid, whether the steam release is set, or whether something is sitting on
or next to the pot. Only start remotely when you loaded and checked the pot
yourself before you left, and with food that's safe to sit until then (see
the food-safety note below).

## Updating

On the Pi:

```bash
cd ~/instantpot/web
git pull
bash deploy/install-pi.sh
```

`git pull` downloads the new version. Running the script again installs any
new Python packages, refreshes the service file and restarts the service.
Your history and the pot's key are kept.

On Windows: `git pull`, then `pip install -r requirements.txt` inside the
activated `.venv`, then restart `python -m potweb`.

## Scheduled starts

The pot has its own "Delay Start" setting, but it holds a **time of day on the
pot's clock**. The original app filled it from a clock-time picker that
defaulted to 7:30 am, so it only works when the pot's clock is set right. This
app never uses it.

Instead, the **server** keeps the schedule in its database, using the clock of
the laptop or Pi. At the start time it sends an ordinary "start now" command.
As a result:

- The pot's clock never matters.
- The laptop or Pi must be **on, awake and running the server** at the start
  time. A Pi is ideal; a laptop that goes to sleep will miss it.
- A schedule survives a server restart. If the server notices a start more
  than 10 minutes late (for example, because it was off), it marks the start
  **missed** and doesn't cook late.
- A start is only sent when the pot reports that it's idle. If the pot is
  already running, the scheduled start is skipped and marked "didn't start".
  If the pot can't be reached, the server keeps retrying for those 10 minutes.
- Only one start can be scheduled at a time, up to 24 hours ahead.
- **Ready by** works backwards from the time you pick: the cook time plus a
  heat-up allowance. The allowance defaults to 15 minutes for pressure
  programs and 0 for slow cook, sauté, yogurt and keep warm. Pressure release
  time isn't included, so add a few minutes if you use natural release.

**Food safety:** perishable food (meat, fish, dairy, eggs, cooked leftovers)
shouldn't sit at room temperature for more than 2 hours, or 1 hour in a hot
kitchen. For longer delays use shelf-stable ingredients such as dry rice,
grains or beans.

## Troubleshooting

- **"The pot rejected the saved local key"**: the pot reached the internet and
  re-registered, or it was reset. Block its internet, factory-reset it, run
  `provision` again, then restart the server.
- **"No Instant Pot answered discovery"**: check that the pot shows as online
  in your router, that client isolation is off, and that the PC or Pi is on
  the same network (not a guest network). As a test, try `--host <pot IP>`.
- **The Pi service won't start**: run `journalctl -u instantpot-web -n 50 --no-pager`
  to see why. Re-running `bash deploy/install-pi.sh` fixes a missing `.venv`,
  packages or history folder.
- **Temperatures** are the pot's raw sensor values and appear to be °C.
  **Timer 1 / Timer 2** are the stored timers, shown as hours:minutes.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE). This project builds on the
[`instantpot-local`](https://github.com/gkfabs/InstantPot) library by gkfabs, which is licensed under GPL-3.0, so this
web app uses the same license. It isn't affiliated with or endorsed by Instant
Brands or Midea.
