# seedream

Generate videos through [OpenRouter](https://openrouter.ai) from a local web
UI. The default model is Seedance 2.0 Fast. Images can be added as the first
frame, the last frame or style references. Requests are billed by OpenRouter.

## Windows: quick start

1. Unzip the folder anywhere you like, for example `Documents\seedream`.
2. Double-click **Start Seedream.bat**.
   - The first run installs Python 3.12 if needed (it asks first), sets up
     everything and puts a **Seedream** shortcut on your desktop.
   - After that, start it with the desktop shortcut.
3. The app opens in your browser at http://127.0.0.1:8754/. Open
   **Settings** and paste your own OpenRouter API key.
4. Keep the black window open while you use seedream. Close it to stop.

Your key, history and settings are kept in `%USERPROFILE%\.config\seedream-web\`
and never go inside this folder, so you can share the folder safely. Videos are
saved to the `Production` folder inside it.

If Windows SmartScreen warns about the .bat file, choose *More info → Run anyway*.

## Setup

Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The launcher uses `.venv` automatically, so there is nothing to activate.
Pillow powers thumbnails and reference optimization. Without it the app still
runs, with those features off, and warns you at startup.

Save your API key in the web UI under Settings, or set `OPENROUTER_API_KEY`.

## Web UI

```sh
./seedream-web.py                  # http://127.0.0.1:8754/
./seedream-web.py --port 9000 --no-browser
```

## Where things live

| What | Where |
|---|---|
| Generated files | The folder set in Settings; by default `Production/` inside the project, or next to it if only that one exists |
| Settings, gallery, spending, saved prompts, references, thumbnails | `~/.config/seedream-web/` |
| Python backend | `src/seedream/` |
| Frontend | `web/src/*.ts` compiled to `web/dist/`, plus `web/index.html` and `web/style.css` |

Damaged data files are never overwritten: they are renamed to
`<name>.corrupt-<timestamp>` next to the original, with a warning on the console.

## Environment variables

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | API key |
| `SEEDREAM_CONFIG_DIR` | Data folder for the web UI, instead of `~/.config/seedream-web` |
| `SEEDREAM_OUT_DIR` | Default output folder |
| `SEEDREAM_OFFLINE=1` | Skip fetching model lists (used by the tests) |

## Development

```sh
.venv/bin/python -m unittest discover -s tests   # offline; never uses your key or spends money
cd web && npm ci && npm run build                 # only needed after changing web/src
```

`web/dist/` is checked in as build output, so the app runs without Node. The
server rebuilds it at startup when `web/src` is newer and `tsc` is installed.
