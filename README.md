# seedream

Generate videos through [OpenRouter](https://openrouter.ai) from a local web
UI. The default model is Seedance 2.0 Fast. Images can be added as the first
frame, the last frame or style references. Requests are billed by OpenRouter.

## Windows: quick start (no Python or terminal needed)

1. Right-click the seedream zip file and choose **Extract All...**, then open
   the extracted folder.
2. Double-click **Start Seedream**.
   - The first time, a seedream window shows a progress bar while it sets
     everything up. This takes a few minutes and needs an internet connection.
     It downloads a private copy of Python into the `runtime` folder, so
     nothing is installed on the rest of the PC and no admin rights are needed.
   - It adds a **seedream** shortcut to the Desktop and the Start menu. Use
     that from then on.
3. seedream opens in your web browser. Click the menu (top right) →
   **Settings** and paste your OpenRouter API key.
4. The small seedream window stays open while seedream runs. You can minimize
   it. Close it or click **Stop seedream** when you are done.

If Windows shows "Windows protected your PC", click **More info** → **Run anyway**.
If something goes wrong, the window says so; the `logs` folder holds the details.

Your key, history and settings are kept in `%USERPROFILE%\.config\seedream-web\`,
not in this folder. Videos are saved to the `Production` folder inside it.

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
