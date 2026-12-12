# Claude update

Paste the update directly below. Summarize changes, changed files, checks and results, and anything still untested.

---

## Windows: public-link / cloudflared reliability + dufs bundling + settings cache (merged onto the Android tunnel work)

Scope: `windows/` only (plus `build.py`). Started from a report of cloudflared.exe surviving after
"share then close the app", the public-link switch lagging / not coming back on quickly, dufs not being
bundled, and no cache controls in Settings. This was done in two passes: first against the baseline
source, then re-applied onto a newer zip that had independently picked up the Android tunnel work and a
rebuilt Windows sharing UI (per-address toggle switches + a public-link toggle, router/UPnP forwarding
removed). The per-address toggle UI turned out to be the exact switch the "lag / doesn't come back"
report was about, so the fixes below now sit directly under that real switch.

### Changed files
- `windows/core/netsetup.py` (`AutoSetup`)
  - Root cause of the orphaned `cloudflared.exe`: `stop()`/`stop_tunnel()` only killed `self.tunnel` if it
    had already been fully assigned. Closing the app (or flipping the link switch off) while cloudflared
    was still downloading / waiting for its URL left nothing to kill it, so it ran forever.
  - Added `_tunnel_lock` + a `_tunnel_gen` counter: the helper process is now published to `self.tunnel`
    the instant it's spawned (`_spawn_tunnel`), and any stop bumps the generation and kills whatever is
    currently referenced immediately — even mid-start. `_start_tunnel`/`_tunnel` check the generation
    before publishing a success, so a stop that lands while a new link is coming up is honored instead of
    silently resurrecting the old state.
  - Added `_closed` (a `threading.Event`), set by `stop()`; `_live()` now returns `False` once set, so the
    checklist aborts cleanly on teardown.
  - `stop_tunnel()` no longer waits on the big checklist lock, so "stop" takes effect right away instead of
    lagging behind an in-flight start — this is what made the toggle switch feel laggy and occasionally
    fail to "come back" after a quick off/on.
  - `verify_url()` gained a `timeout` parameter; the "already up, just confirm" recheck path is now more
    tolerant (3 tries / 2s / 15s timeout instead of 2 / 1s / 8s) so a share that's slow to answer mid-transfer
    doesn't get spuriously flagged as not answering.
  - Merged cleanly with the newer baseline's own `_tunnel_mode` tracking in `start_tunnel()`/`stop_tunnel()`
    (kept as-is) and its router-removal / `fix_firewall()` additions (untouched).
- `windows/ui/app.py` (`quit_app`)
  - Added a last-resort `QuickTunnel.reap_orphans()` / `SshTunnel.reap_orphans()` sweep right before
    `destroy()`, as a backstop in case a tunnel was still mid-start when the window closed.
- `windows/core/transfer.py` (`parse_payload`)
  - Real bug found here: the Sender's "Copy" button for a public link copies multi-line text (link + user +
    PIN), but the parser only recovered the PIN when the pasted text was *exactly two words*. Pasting the
    real copied text into Receive → Add sender → Paste silently dropped the PIN, which blocked receiving
    over a cloudflared link from inside the app. Fixed by searching the pasted text for a `PIN: ...` label
    (`_PIN_LABEL_RE`) before falling back to the old two-word rule. Copy → Paste roundtrip now works.
- `build.py`
  - dufs (~2 MB) is now bundled into Windows outputs by default; `--no-bundle` opts out (was previously
    opt-in via `--bundle` / a GUI checkbox). Removed the bundle checkbox from the interactive build-options
    dialog and simplified the help text / final summary line accordingly.
- `windows/ui/dialogs.py` (`SettingsDialog`)
  - Removed the manual dufs path override (Browse… / Apply / Auto-detect) since dufs now always ships
    bundled; replaced with a short read-only "bundled with the app" status line. Removed the now-unused
    `rc_browse`/`rc_apply`/`_rc_applied`/`rc_auto` handlers.
  - Added a new "Storage" section: shows the config folder path + on-disk size, with "Open folder",
    "Clear saved history" (clears the Sent/Received `History` lists), and "Reset settings" (clears
    `settings.json` back to defaults; shares and saved senders are kept either way) buttons.

### Checks / results
- `python3 -m py_compile` across the whole tree (every `.py` file): all pass, no syntax errors.
- Diffed the merge against the newer baseline file-by-file to confirm only the five files above changed,
  nothing else (including the Android sources) was touched or clobbered.
- Traced the call sites by hand (sender.py's `create_link`/`stop_link`/`toggle_address`,
  `AutoSetup.run`/`recheck`/`start_tunnel`) to confirm the generation-counter logic is exercised by the
  real public-link toggle switch and by app shutdown, and that a fresh `AutoSetup` is always constructed
  per share-start (so the one-shot `_closed` event is never reused across a later run).

### Untested / needs a real Windows machine
- No Windows box or real `cloudflared.exe`/`dufs.exe` binaries available in this environment — everything
  above is reviewed by careful reading and static checks only, not exercised end-to-end.
- Specifically worth a manual pass before shipping:
  - Click "Create public link" (or flip the link switch on), close the app immediately while it's still
    downloading/starting cloudflared — confirm no leftover `cloudflared.exe` in Task Manager.
  - Flip the public-link switch off then on again quickly a few times — confirm it comes back up each time
    without a stale/stuck state.
  - Start a large download through a public link and confirm the link doesn't flip to "did not answer"
    mid-transfer.
  - Copy a public link from the Sender tab, paste it into Receive → Add sender → Paste, confirm the PIN is
    picked up and browsing/downloading works.
  - A fresh build (`python build.py`) to confirm dufs is bundled without passing `--bundle`, and that
    Settings shows the new Storage section with working Open folder / Clear saved history / Reset settings
    buttons.
