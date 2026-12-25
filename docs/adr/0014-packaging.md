# ADR-0014: How Thera is packaged

**Status:** Accepted
**Date:** 2026-12-25

## Context

Thera is a Rust program that needs a Python program. Users have neither Python 3.12 nor our
libraries.

## Decision

- PyInstaller turns the backend into a folder with its own Python (28 MB). A folder and not a
  single file, because a single file unpacks itself at every start.
- Tauri packs that folder as a resource into a `.deb` (17 MB) and an AppImage (90 MB, with
  WebKit).
- The release is built on Ubuntu 24.04. A package runs on that glibc or a newer one, so the build
  machine is the oldest system Thera supports.
- `scripts/check app` tests the installed package, not only the source.
- Programs that Thera starts get the user's own environment back, without the library paths of the
  AppImage and of PyInstaller (`desktop/environment.py`).

## Consequences

- No Flatpak or Snap: their sandboxes exist to prevent what Thera does.
- The AppImage tools are downloaded by Tauri while bundling and are not pinned by us. If that
  download breaks one day, `npx tauri build --bundles deb` still works.
- There is no automatic update. A new version is a new download.
