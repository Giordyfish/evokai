# Evokai Desktop: the program

What people read is [docs/desktop.md](../docs/desktop.md). This folder is how the program is built.

- `src-tauri/`: the window, the icon beside the clock, updates, and the care of the service (Rust, Tauri 2). It holds no
  feature: everything a person decides is in the service (`src/evokai/desktop`) and in the console (`admin/`).
- `engine.py`: packs the service (Python, the locked dependencies, the source, the built console) in one archive that
  the installer carries. The window unpacks it once per version.
- `try_engine.py`, `try_program.py`: start what was built on throwaway settings, as a person would, and quit it.
- `publish.py`: names a release's files and writes the list of updates and the checksums.
- `install.sh`, `install.ps1`: the terminal installers.

The window and the service talk through the service's standard input and output, one JSON object per line
(`src/evokai/desktop/window.py`): `ready`, `state`, `policy`, `link`, `ask`, `used`, `failed` from the service; `link`,
`pause`, `resume`, `used`, `stop` and what the window knows (`program`) to it. The end of the input means *stop*: the service puts the AI tools back and ends.

```bash
(cd admin && npm ci && npm run build)
uv run --no-project desktop/engine.py
cd desktop && npm ci && npx tauri build -- --locked      # the installers of this system
```

Every change to this folder is built and tried on Linux, Windows and macOS by `.github/workflows/desktop.yml`; the
release adds the signature of the updates ([releasing](../docs/releasing.md#evokai-desktops-update-key)).
