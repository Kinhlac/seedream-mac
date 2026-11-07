# seedream

Generate images and videos through [OpenRouter](https://openrouter.ai), from a
local web UI or the command line. The default image model is Seedream 4.5 and
the default video model is Seedance 2.0 Fast. Requests are billed by OpenRouter.

## Setup

Python 3.11 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The launchers use `.venv` automatically, so there is nothing to activate.
Pillow powers thumbnails and reference optimization; Pillow and numpy together
power the tone matching of 4K upscales. Without them the app still runs, with
those features off, and warns you at startup.

Save your API key in the web UI under Settings, or set `OPENROUTER_API_KEY`.

## Web UI

```sh
./seedream-web.py                  # http://127.0.0.1:8754/
./seedream-web.py --port 9000 --no-browser
```

## Command line

```sh
./seedream.py "a red panda astronaut floating in space, studio lighting"
./seedream.py --resolution 2K --aspect-ratio 16:9 --count 4 --out-dir shots "cat on a hoverboard"
./seedream.py --model openai/gpt-image-2 "a lighthouse at dusk"
./seedream.py --upscale photo.jpg --out-dir upscaled
./seedream.py --subject me.png --outfit jacket.png --background nyc.png \
    "the person from the first image wearing the outfit from the second image, standing in the scene from the third image"
```

The CLI takes the key from `--api-key`, then `OPENROUTER_API_KEY`, then the web
UI settings. The web UI checks its saved settings first, then the variable.

## Where things live

| What | Where |
|---|---|
| Generated files | The folder set in Settings; by default `Production/` inside the project, or next to it if only that one exists |
| Settings, gallery, spending, saved prompts, references, thumbnails | `~/.config/seedream-web/` |
| Python backend | `src/seedream/` (`core.py` is shared by the CLI and the server) |
| Frontend | `web/src/*.ts` compiled to `web/dist/`, plus `web/index.html` and `web/style.css` |

Damaged data files are never overwritten: they are renamed to
`<name>.corrupt-<timestamp>` next to the original, with a warning on the console.

## Environment variables

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY` | API key |
| `SEEDREAM_CONFIG_DIR` | Data folder for the web UI, instead of `~/.config/seedream-web` |
| `SEEDREAM_OUT_DIR` | Default output folder |
| `SEEDREAM_CONFIG` | Settings file the CLI reads the key from |
| `SEEDREAM_OFFLINE=1` | Skip fetching model lists (used by the tests) |

## Development

```sh
.venv/bin/python -m unittest discover -s tests   # offline; never uses your key or spends money
cd web && npm ci && npm run build                 # only needed after changing web/src
```

`web/dist/` is checked in as build output, so the app runs without Node. The
server rebuilds it at startup when `web/src` is newer and `tsc` is installed.
