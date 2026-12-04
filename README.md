# seedream for Mac

Generate videos through [OpenRouter](https://openrouter.ai) from a local web
UI. The default model is Seedance 2.0 Fast. Images can be added as the first
frame, the last frame or style references. Requests are billed by OpenRouter.

## Install (no Python or coding needed)

You need a Mac with macOS 11 Big Sur or newer (Intel Macs: macOS 10.15 or
newer) and an internet connection. You do not need an admin password.

1. On this page, click the green **Code** button, then **Download ZIP**.
2. Open your **Downloads** folder. If you see a `.zip` file instead of a
   folder, double-click it to unzip it.
3. Open the seedream folder and double-click **Start Seedream**.
4. The first time, your Mac blocks it, because it was downloaded from the
   internet:
   - Click **Done** (or **OK**).
   - Open the Apple menu → **System Settings** → **Privacy & Security**.
   - Scroll down to the message about "Start Seedream" and click
     **Open Anyway**. Enter your Mac password (or use Touch ID) and click
     **Open Anyway** again.

   On older macOS, a right-click (or Control-click) on **Start Seedream**
   followed by **Open** does the same.
   If your Mac asks whether Terminal may access your Downloads folder, click
   **Allow**.
5. A Terminal window shows the setup. The first time it takes a few minutes:
   it downloads a private copy of Python just for seedream, so nothing else
   on your Mac changes.
6. seedream opens in your web browser. Click the menu (top right) →
   **Settings** and paste your OpenRouter API key.

You can now close the Terminal window and delete the downloaded folder and
zip file.

## Using seedream

- Open **seedream** from the Dock. You can also find it with Spotlight: press
  Command-Space and type `seedream`.
- seedream stays in the Dock while it runs. Click its icon to open it in the
  browser again.
- When you are done, right-click the seedream icon in the Dock and choose
  **Quit**. If videos are still being made, seedream asks first. Videos that
  are still being made when you quit keep going at OpenRouter, and they are
  saved the next time you open seedream.
- Your videos are saved in your **Movies** folder, in **seedream**. You can
  choose another folder in Settings.

## Update

Download the ZIP again and double-click **Start Seedream**, as in the install
steps. It keeps your key, history and settings, and only downloads what
changed.

## If something goes wrong

- The Terminal window or a seedream message says what happened.
- The details are in `~/Library/Application Support/seedream/logs`. To open
  that folder, click Finder → **Go** menu → **Go to Folder...**, paste the
  path and press Return. Send those files to whoever gave you seedream.
- Running **Start Seedream** again repairs the installation.

## Where things are

| What | Where |
|---|---|
| The seedream app | `~/Applications/seedream.app` (and in the Dock) |
| Videos | `~/Movies/seedream`, or the folder set in Settings |
| Key, history, settings, saved prompts, references | `~/.config/seedream-web/` |
| The program, its private Python and the logs | `~/Library/Application Support/seedream/` |

To uninstall, quit seedream, then delete `seedream` from the Applications
folder in your home folder and delete
`~/Library/Application Support/seedream`. Delete `~/.config/seedream-web`
too to remove your key and history, and drag the Dock icon out of the Dock.

## How it works

`Start Seedream.command` runs `scripts/setup-mac.sh`, which:

1. copies the program into `~/Library/Application Support/seedream/app`;
2. downloads a standalone Python ([python-build-standalone], pinned and
   checked against its SHA-256) into `.../seedream/runtime`;
3. installs `requirements.txt` with that Python's pip, using prebuilt wheels
   only (a source build would make macOS offer to install developer tools);
4. compiles `scripts/seedream-app.applescript` into a stay-open applet at
   `~/Applications/seedream.app`. It is made on the Mac, so Gatekeeper never
   quarantines it. The script also adds it to the Dock the first time, then
   starts it.

The applet calls `scripts/seedream-mac.sh` to start the server on
`127.0.0.1:8754`, to check it every few seconds, to count running videos
before quitting, and to stop it.

Every step is skipped when it is already done, so a re-run is quick, and a
changed `requirements.txt` or Python version is picked up automatically.

[python-build-standalone]: https://github.com/astral-sh/python-build-standalone

## Development

Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./seedream-web.py                                 # http://127.0.0.1:8754/
./seedream-web.py --port 9000 --no-browser
.venv/bin/python -m unittest discover -s tests    # offline; never uses your key or spends money
cd web && npm ci && npm run build                 # only needed after changing web/src
```

The launcher uses `.venv` automatically, so there is nothing to activate.
Pillow powers thumbnails and reference optimization. Without it the app still
runs, with those features off, and warns you at startup.

`web/dist/` is checked in as build output, so the app runs without Node. The
server rebuilds it at startup when `web/src` is newer and `tsc` is installed.

Damaged data files are never overwritten: they are renamed to
`<name>.corrupt-<timestamp>` next to the original, with a warning on the console.

### Environment variables

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | API key |
| `SEEDREAM_CONFIG_DIR` | Data folder for the web UI, instead of `~/.config/seedream-web` |
| `SEEDREAM_OUT_DIR` | Default output folder (the Mac app sets `~/Movies/seedream`) |
| `SEEDREAM_OFFLINE=1` | Skip fetching model lists (used by the tests) |
| `SEEDREAM_PYTHON_URL`, `SEEDREAM_PYTHON_SHA256` | Setup only: download Python from elsewhere (a mirror), checked against this hash |
