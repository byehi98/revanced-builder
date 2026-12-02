# ReVanced Magisk Module Builder

This project is an extensive ReVanced builder that can create Magisk modules and non-root APKs for various Android applications. It automates the process of fetching patches, the ReVanced CLI, and the target APKs, and then applying those patches.

## Tech Stack
- **Primary Language:** Bash
- **Environment Management:** Nix (`flake.nix`, `flake.lock`)
- **Key Dependencies:** OpenJDK 21, `jq`, `zip`, `curl`/`wget`, `aapt2`, `apksigner`, `apkeep`, `gplaydl`
- **Validation Dependencies:** Python 3.12+, ShellCheck and Node.js. They are part of the Nix dev shell and are installed by `.github/workflows/validate.yml`.
- **apkeep:** pinned in `flake.nix` to a specific upstream release binary, because nixpkgs-unstable still carries 0.18.0. Only apkeep's `apk-pure` source is used — Google Play is deliberately not, since it is unusable here (anonymous requests are rejected on apkeep >= 1.0.0, and authenticated ones exit 0 while downloading nothing). `apk-pure` needs `-o acknowledge_dangers=true` or apkeep >= 1.1.0 refuses to run, and it exits 0 even when a version is unavailable, so `dl_apkeep` checks for a downloaded file rather than trusting the exit code.
- **Configuration:** TOML (`config.toml`)

## Project Structure
- `build.sh`: The main entry point for the build process.
- `utils.sh`: Contains common helper functions for configuration parsing, downloading, and patching.
- `config.toml`: The root config — global settings plus a pointer to the app config directory.
- `configs/`: One TOML file per patch author, each holding that author's app tables. All of them are merged into the root config by `toml_prep`.
- `CONFIG.md`: Documentation for the configuration options available in `config.toml` and the per-author files.
- `Makefile`: Local entry points — `make site`, `make preview`, `make check`, `make clean`.
- `scripts/`: Dependency-free Python tooling for config generation/validation, site generation, icons and project-link checks.
- `site/`: Static Obtainium catalogue. `site/data.json` and `site/apps/` are generated and git-ignored; `site/icons/` is committed.
- `bin/`: Contains pre-compiled binary utilities for different architectures and tools (`aapt2`, `htmlq`, `toml`, `apksigner.jar`, `apkprep.jar`, `ApkPrep.java`).
- `module/`: Template for the Magisk module structure.
- `ksu_profile/`: Source code for KernelSU profile integration.
- `temp/`: Directory used for temporary files during the build process.
- `build/`: Directory where final APKs and Magisk modules are placed.

## Configuration Layout
`toml_prep` accepts a single TOML file but merges an include tree into it:

- `app-configs = "configs"` — merge every `*.toml` in that directory, sorted by name.
- `imports = ["a.toml", "b.toml"]` — merge those files in the listed order (a bare string is also accepted).

Paths are resolved relative to the directory of the file that names them, and each file may declare its own `app-configs`/`imports`. `toml_merge` keeps a set of already-merged files, so an import cycle terminates rather than recursing forever, and it errors out on a duplicate app table name instead of letting one app silently shadow another. Both keys are stripped from the result, so a merged config is indistinguishable from a single-file one — `toml_prep` output matches what the old one big `config.toml` produced.

`toml_get_table_main` treats every non-object value as a global setting, so new globals can be added to the root config freely.

## Core Workflows
### Build Process
1. **Environment Setup:** `build.sh` sources `utils.sh` and checks for required tools (`jq`, `java`, `zip`).
2. **Configuration Parsing:** The script parses the root config, merging in every file under `app-configs`/`imports`, to determine build parameters (compression, parallel jobs, etc.).
3. **Prebuilt Acquisition:** Fetches the latest (or specified) ReVanced CLI and patches JARs from GitHub, GitLab or Codeberg.
4. **App Processing:** For each enabled app in `config.toml`:
    - Finds the correct APK version (from Morphe, Aptoide, APKeep, APKCombo, APKMirror, APKPure, archive, direct, gplaydl, or Uptodown — see `DL_SRCS` in `utils.sh`).
    - Downloads the APK, walking only the sources the table explicitly configures in `DL_SRCS` order (nothing is added implicitly; `aptoide` is never derived from `pkg-name`/`apkeep`/`gplaydl`) and falling through to the next configured source whenever the current one cannot serve the required version. `apkeep` and `apkpure` also utilize 1-hop signed direct CDN downloads (`d.apkpure.com`) to bypass scraping blocks and Cloudflare issues.
    - Applies patches using ReVanced CLI.
    - Packages the result as an APK or Magisk module.

### Download Source Fallbacks
An app table may declare several `<source>-dlurl` keys at once. Only the keys that are present take part in the fallback chain (none are added implicitly), so listing more sources makes a build more resilient to a single site being down, rate-limited or missing a version. Every table needs at least one of them or `build.sh` aborts.

The fallback order is:
`morphe` → `aptoide` → `apkeep` → `apkcombo` → `apkmirror` → `apkpure` → `archive` → `direct` → `gplaydl` → `uptodown`.

Sources from `helper-for-morphe` integrated into the builder:
- **Morphe Resolver (`morphe`):** Fast API query to `api.morphe.software` which discovers direct APKMirror and Uptodown download links.
- **Aptoide API (`aptoide`):** Native REST integration (`ws75.aptoide.com/api/7/`) with zero Cloudflare, no CAPTCHAs, full version history, and direct downloads from `pool.apk.aptoide.com`.
- **APKPure Direct CDN (`d.apkpure.com`):** 1-hop signed CDN download for fast headless acquisition of APK/XAPK builds before running apkeep or scraping.

Only keep sources that actually work for a given package. `apkpure` in particular scrapes `<url>/versions`, and APKPure returns `410` for apps it has no version history for — a dead entry there is just a wasted request, so omit it rather than shipping a URL that can never resolve.

### Validation
`make check` runs the same gate as `.github/workflows/validate.yml`: shell syntax
and ShellCheck, Python/JavaScript syntax, canonical config style, config schema,
a fresh offline catalogue plus `check_site_data.py`, and the project-link check.
Never hand-edit generated site data; regenerate it with `make site`.

### Signing
`ks.keystore` and `ks-p12.keystore` are public test keys; they are not secrets.
`utils.sh` exposes `RVB_KEYSTORE`, `RVB_KEYSTORE_PASS`,
`RVB_KEYSTORE_ENTRY_PASS`, `RVB_KEYSTORE_ALIAS` and `RVB_PATCHER_KEYSTORE` so a
fork can sign with its own certificate without editing tracked files.

### Development Conventions
- **Error Handling:** Use `abort "message"` to terminate the script with an error message and cleanup.
- **Logging:** Use `pr` for success/info messages, `epr` for errors, and `wpr` for warnings.
- **Shell Hygiene:** Scripts should start with `set -euo pipefail`.
- **Binary Utilities:** Architecture-specific binaries are located in `bin/` and used as needed (e.g., `aapt2`, `toml`).

## Command Reference
- `./build.sh`: Run the full build process.
- `./build.sh [--app <table>]`: Build only the named app table(s). `--app` may be repeated, and a bare table name works in its place (`./build.sh Google-Photos-Akash-Sriram`). An explicit `--app` also builds an app whose table has `enabled = false`.
- `./build.sh --list-apps`: Print every app table name found in the config.
- `./build.sh clean`: Remove temporary and build directories.
- `./build.sh <config.toml> --config-update`: Update the configuration file.
- `./add-app.sh <app-name> <patch-source> [package-name]`: Add or update an app table in `configs/<owner>-<repo>.toml` using the canonical config style (standard header, key order, aligned `=`) and an `<app>-<rv-brand>` table name like `[TradingView-hxreborn]`. Supports `--link <morphe-add-source-url>` (GitHub, GitLab and Codeberg links), `--json`, `--dry-run`, `--table`, `--brand`, `--cli-source` and preserves existing comments/unmanaged keys. Name/package resolution checks the site catalog (`morphe-patches.software/data/catalog.json`) first, using exact normalized matches and failing with a candidate list when ambiguous, then falls back to existing configs, the GitHub release index and the Morphe archive. New tables get `aptoide-dlurl` and `apkeep-dlurl`; `morphe-dlurl` is only added with `--morphe`.
- `bash build-termux.sh`: Specialized build script for Termux environments.
- `python3 scripts/prune_releases.py [--apply]`: Delete GitHub releases that are no longer referenced by the README build-status links, `site/data.json` or the module update files on the `update` branch. Runs as a dry run unless `--apply` is passed; the newest release is always kept.
- `make site`: Generate `site/data.json` and `site/apps/*.html`.
- `make preview`: Generate the site and serve it on `http://localhost:8000`.
- `make check`: Run the full local validation gate.
- `make clean`: Remove build, temp and generated site artifacts.
