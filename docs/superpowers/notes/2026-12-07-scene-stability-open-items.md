# Scene stability — open items after the branch (2026-12-07)

Minor findings the task and final reviews deferred (none blocks use). Copied from the final review's triage; the review workspace is deleted.

**Can wait:**
- T2 M1 (no package round-trip test for `looks`/`animal_body`): correct by derivation.
- T2 M2 (exports always carry the new keys, so an older app rejects the package): local, single user.
- T2 M3 (every `TextError` becomes 502): the message is still shown.
- T2 M4 (no length limit on the model): harmless.
- T3 M1 (the Drawn as box stays editable while "Write from description" runs): an edge case; disable it later.
- T3 M2 (no busy text; the button works with an empty description): polish.
- T3 M3 (weak "Saved" wait in the e2e): low flake risk.
- T3 M4 (test fixtures written by hand): test hygiene.
- T4 M1 (the scene's consistency sentence says "same outfit" for real animals): the reference images
  dominate; follow up.
- T4 M3 (`what_it_is` lowercases): cosmetic.
- T4 M4 ("an unicorn"): cosmetic.
- T4 M5 (an empty `looks` loses the species): see M2 above. Recommended, not blocking.
- T4 M6 (negations in the prescribed wording): spec wording; worth an A/B test.
- T4 M7 (repetition): fine.
- T4 rereview minors: the "-ing" participle cut, `_BODIES` last-word match, the 4-word cap on long
  compound colours, blank-line style, species found in a detail. All rare, harmless fallbacks.
- T5 M1 (a comic beat over two panels gets a false "(not in the picture)" label): misleading but
  blocks nothing.
- T5 M2 (warnings look like blocking problems): add "(does not block approval)" in a later pass.
- T5 M3 ("looks" vs "drawn as" labels in the planner): low.
- T5 M4 (the message shows ids, not names): plain-words polish.
- T6 M1: done in T8 (`unload_all` waits).
- T6 M2 (unloading a system Ollama's models): matches the spec.
- T6 M4 (Remove deletes the model from the author's own system Ollama): the author clicked Remove.
  Add "(from the Ollama already on this computer)" later.
- T6 M5 (free-port race): self-heals.
- T6 M6 (no closed flag): bounded by the supervisor.
- T6 M7 (leftover `download.part` at quit): cleaned at the next install.
- T6 M8 (cache folder changed during an install): fails cleanly.
- T6 M9 (no free-space check): not required.
- T6 M10: done in T8 (process group).
- T6 M11 (loopback exposure): the standard Ollama posture.
- T6 M12 ("Clear cache" wording): reword later.
- T6 M13 (`~/.ollama` left in the author's home): housekeeping. **Tell the author.**
- T6 extra (`Event.set()` in the signal handler; the supervisor's return code on a signal): negligible.
- T7 M1 (the scratchpad path in `test_local_gpu.py`): the test skips; tidy it later.
- T7 M2 (the fake checker counts per illustration for its whole life): e2e order dependence; document it.
- T7 rereview (dropped synonyms feline, canine, cattle, ewe, hog, doggy): cheap; add them soon. A
  "feline" answer gives a false "missing" and costs 2 remakes.
- T7 rereview (guinea pig asymmetry; a class word claimed twice; last kind wins; a fairy hides a
  missing human): known trade-offs.
- T8 M1 (a first make that lands after cancel keeps `stage="check"`, so `retry_unknown` would check
  and remake it): narrow, but it spends requests. One line; fix with I2.
- T8 M2 (`close()` may block about 10 s on the checker's unload): only at quit.
- T8 M3 (the log shows the wrong timeout): cosmetic.
- T8 M4 (the store docstring says "immutable"): doc.
- T8 M5 (remakes cut by the limit are not in the timeline; a remake error on a "complete" item is
  invisible): UX follow-up. Task 9 did not pick it up.
- T8 M6 (cross-book GPU, `before_engine_request` unused): see M6; pre-existing architecture.
- T8 M7 (`killpg` after reap): tiny risk.
- T8 M8 (an unknown remake outcome is not retryable): money-safe as it is.
- T8 rereview M1 (a run cancelled during the probe reads `check=True` in memory): cosmetic.
- T8 rereview M2 (the prepare step is invisible to `wait_idle`): harmless.
- T8 rereview M3 (an extra probe): negligible.
- T9 M1 (`problems.join` unguarded): the backend always writes `problems`; harden later.
- T9 M2 (a test title claims more than it tests): rename.
- T9 M3 (unstyled `.checked` div): harmless.
- T9 M4 (the e2e leaves the fake engine installed and depends on order): add a comment or reset it.

Also open:
- T7: dropped synonyms (feline, canine, cattle, ewe, hog, doggy) — a model answer of "feline" would read as a missing cat; cheap to add to the species table.
- T8 M1: a first make that lands after a cancel keeps stage "check"; retry_unknown may check and remake it (local books).
- Settings hint for the checker says "remakes"; untrue for OpenAI books (moot once paid providers go).
- `_work`'s finally only catches OSError around _settle_locked.
- Flakes seen once: full-book.spec.ts:29 (e2e), test_api_progress_events.
- Real GPU run of 3 Ruby scenes with the checker: not done (GPU busy with another project's Ollama).
