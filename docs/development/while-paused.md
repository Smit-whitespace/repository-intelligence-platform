# While Development Is Paused

> **Last Updated:** Sprint 20
> **Audience:** Whoever keeps using RIP, or picks it up again

---

Development pauses after Sprint 20. RIP needs no service and no network for its checks, so most of it stays as it is. This page says what can still go wrong, how you notice it, how to turn a part off, and what is unfinished.

## What can go wrong

| What | How it shows itself | What to do |
|---|---|---|
| **The TypeScript parser no longer loads,** for example after a change of Python or of the system. Its version is pinned in `pyproject.toml`, so it does not change by itself | `Did not run: import rules for TypeScript (the parser could not load)`, and the same for `removed names in TypeScript`. The hook says `RIP could not finish every check` and lets the commit through. `rip boundaries` exits with 2. Python files are still checked | `uv sync --locked` in a checkout, or install the `rip` tool again |
| **The Python that RIP runs on is gone** (environment deleted, tool moved or upgraded) | On every commit the hook says that RIP's check did not run, and how to install it again. **The commit goes through unchecked, also with a secret file** | Install RIP, then `rip review --install-hook` again |
| **New Python syntax.** RIP reads Python with its own version, 3.12, so later syntax can't be parsed | `syntax this Python cannot read` beside the file, under "Not checked by the import rules" and "Not checked for removed names". `--impact` names the file too. `rip boundaries` exits with 2 if a rule is about it. The checks that use patterns still work | Raise `requires-python` in `pyproject.toml` and run all tests |
| **New TypeScript syntax** | The file is named as `read only in part`. RIP skips what it can't read, so an import or a use in that part can be missed. This alone never changes an exit code | Raise the two `tree-sitter` versions in `pyproject.toml`, then run the tests and `python -m eval.graph` ([how](../architecture/backend/graph.md#how-it-is-measured)) |
| **A provider changes the format of its keys** | **Nothing shows it.** RIP-S4 and the masking for a model just don't know the new shape | Add the shape to `_CREDENTIAL_SHAPES` in `backend/app/review/values.py`. Use gitleaks or detect-secrets beside RIP |
| **A folder named in a rule is renamed** | RIP-B3 in the review, `no file matches "cannot_import" of rule ...`, and `rip boundaries` exits with 2, so CI fails | Correct the path in `rip-rules.toml` |
| **A new folder that no rule names** | **Nothing shows it.** In this repository, the rules for Repository and Graph list the folders of `backend/app/` one by one | Add the folder to both lists |
| **`--impact` gets slower as the repository grows.** It took 4.3 to 5.0 s here for about 550 source files, and 19 s while the laptop's processor ran at half speed | You wait longer. After 30 s it stops and says how many files it did not look at. The hook is not affected | Nothing to set. Saving what was read to disk would help most ([roadmap](../roadmap/README.md)) |
| **A damaged or crafted TypeScript file** | RIP stops reading a file after 5 s of work and names it as not read. Each check and each version of a file has its own 5 s, so a commit with several such files waits longer | Repair the file. For one commit, `git commit --no-verify` skips every check, the one for secret files included |
| **The Graph tab or an agent shows an older answer** | The tab says that it may be from before your last edit, and the MCP answer has `outdated: true`. In a very large project the first graph takes minutes | Ask again a little later |
| **A large repository and a common name** | `Did not run: removed names (more than 200 files mention a removed name)`. The commit goes through | Look for the uses yourself, or run `rip review --staged --impact=all` |

## How to turn each part off

| Part | Switch |
|---|---|
| The whole hook | `rip review --uninstall-hook`. For one commit, `git commit --no-verify`, which also skips the check for secret files |
| Blocking on findings | `rip review --install-hook` without `--block` replaces the hook by one that only warns. A staged secret file still blocks |
| One finding | A note with a reason ([how](../architecture/backend/review.md#accepting-a-finding)) |
| Import rules (RIP-B1 to B3) | Delete the rule, or the whole `rip-rules.toml`. That is itself a finding, RIP-B2, so a hook that blocks needs `RIP_ACCEPT_REVIEWED=1` for that commit. Without the file `rip boundaries` exits with 2: also take the step "Import rules" out of `.github/workflows/ci.yml` |
| Keys in ordinary files (RIP-S4) | **No switch.** Accept single findings with a note. To remove the check, take `check_ordinary_keys` out of `_line_findings` in `backend/app/review/engine.py` |
| Removed but still imported (RIP-G1) | **No switch.** It only warns. To remove it, take `check_removed_names` out of `review_staged` in the same file |
| `--impact` on the command line | Off unless you ask for it |
| The same list on the Review page and in MCP | **No switch.** It never blocks, and if it fails the other results are still shown |
| Graph tab, `file_graph` and `find_usages` | **No switch.** The graph is built only when one of them is used. Some MCP clients can refuse single tools |
| The TypeScript parser | **No switch.** It is loaded only when a TypeScript or JavaScript file has to be read |

After a change in the code, install the `rip` tool again if you use it outside the checkout.

## Open work

**1. The `qwen3:14b` measurement of Sprint 19.** 14 of 48 held-out changes are done; `planted` and `external` were never run on it. All three sets needed about 10.7 more hours on the laptop used. The run file continues only with the code it was started with, `5ff909a`. It is in `.eval-runs/`, which is not committed, so this works only in the checkout that has it. With Ollama running and `qwen3:14b` installed, in PowerShell from the repository root:

```powershell
$main = (Get-Location).Path
git worktree add --detach ../rip-5ff909a 5ff909a
cd ../rip-5ff909a/backend
$env:RIP_MODEL_CONFIG_PATH = "$main/.eval-runs/sprint-19/models-14b.json"
& "$main/.venv/Scripts/python.exe" -m eval.review.opinion run --set holdout --json "$main/.eval-runs/sprint-19/measure/holdout-14b.json"
```

It saves after every change, so it can be stopped. To go on, run the block again without the `git worktree add` line. Then run `--set planted` and `--set external`, each with a new file, and judge the results ([how](../architecture/backend/review.md#measuring-the-opinion)). Afterwards: `git worktree remove ../rip-5ff909a` from the repository root.

**2. The owner's 30 labels of Sprint 18,** which say how far to trust the published share of supported claims. From `backend/`: `uv run python -m eval.citations label --dir ../.eval-runs/sprint-18/support`, then the same with `report`.

**3. More search results in the space left in an answer's context.** It showed 53 of 87 expected files instead of 47 in the [early test](../sprints/sprint-20.md#early-test-for-answers). Whether answers get better is not measured, and there is no command for it yet.

**4. The next sprints:** report mode, saving what was read to disk, and voice ([roadmap](../roadmap/README.md)). Each needs its own design first.

Smaller points are under "Known Technical Debt" in the [Sprint 20 report](../sprints/sprint-20.md#known-technical-debt).
