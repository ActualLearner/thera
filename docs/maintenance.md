# Maintenance

For whoever opens this repo after a long break. Nothing here has to be done on a schedule.

## Something stopped working on its own

| What Thera says | Why | What to do |
|---|---|---|
| "Groq no longer offers this model" | The model was retired. Thera has already tried its second one | Settings → Planner → Model lists what your key can use. For everybody: change `planner_model` in `settings.py` and `GROQ_MODELS` in `planner.py` |
| "Groq's limit is reached" | The free plan's limit per minute or day. Each model has its own, so Thera has tried both | Wait as long as it says |
| "Groq did not accept the key" | The key was deleted or mistyped | Make a new one and paste it in Settings |
| "The credit on your Deepgram account is used up" | Deepgram's free credit is finite | Remove the Deepgram key. Groq takes over speech |
| The same while you speak | The speech model was retired | Settings → Voice → Speech model. For everybody: `whisper_model` and `deepgram_model` in `settings.py` |
| Groq itself is gone | | Settings → Planner → Server takes any address with OpenAI's chat completions API, also a local one such as Ollama (`http://localhost:11434/v1`). The Groq key is not sent there, so enter that server's own key if it needs one. Speech then needs a Deepgram key |
| "Thera’s backend stopped and did not come back" | A crash at start | `~/.thera/log.txt` has the reason |
| "Another program already uses Ctrl+Space" | Often an input method | Choose another shortcut in Settings |

A broken `settings.json` or `keys.json` is set aside as `.broken`, and Thera starts with the
defaults.

## Update dependencies

Versions are locked in `backend/uv.lock`, `package-lock.json` and `src-tauri/Cargo.lock`. Tools
are pinned in `rust-toolchain.toml`, `.nvmrc`, `backend/.python-version` and the two workflows.
Update everything in one PR and let the checks judge it:

```bash
(cd backend && uv lock --upgrade)
npx npm-check-updates -u && npm install
(cd src-tauri && cargo update)
scripts/setup && scripts/check
```

`tauri` in Cargo and `@tauri-apps/*` in npm have to share their minor version, and `gtk` and
`gdkx11` in `Cargo.toml` the version that Tauri uses.

## Release

1. Set the version in `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml`, `package.json` and
   `backend/pyproject.toml`, in a PR.
2. After the merge: `git tag v1.2.3 origin/main && git push origin v1.2.3`.
3. The Release workflow builds the packages, runs the end-to-end test on both, and leaves a draft
   release. Try a package, then publish the draft.

`scripts/build` makes the same packages locally, in `release/`. A package runs on systems with
the glibc of the machine that built it, or a newer one. When the runner in the workflow is
retired, take the next Ubuntu LTS and correct the README.

## Live checks

The tests never call Groq or Deepgram. After a change to `planner.py` or `speech.py`, say or type
one goal in the real app.
