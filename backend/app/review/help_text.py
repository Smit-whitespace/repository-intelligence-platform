"""The text of ``rip review --help`` and ``rip boundaries --help``.

It lives here, under the excluded ``app/review/`` path, because it quotes the
acceptance syntax, which the checks would otherwise read as a note.
"""

EPILOG = """\
Accepting a finding on purpose:
  Put a note on the same line or the line above, in the code file's own
  comment style, with a reason of at least three words:

      rip: accepted RIP-XN — reason

  For example, in Python:   # rip: accepted RIP-E1 — upstream types are wrong, see issue 1234
  in JavaScript:            // rip: accepted RIP-T1 — flaky on CI, tracked in issue 77
  RIP-XN is the check ID shown in the output. Accepted findings are listed
  separately; with --block they still block unless --accept-reviewed is given.

  A key in a .json, .ipynb or .csv file (RIP-S4) needs no note, because those
  formats have no comments: --accept-reviewed is enough. It stays in the report.

  From the pre-commit hook or a GUI git client, where you cannot add the
  flag, commit with RIP_ACCEPT_REVIEWED=1 set in the environment instead,
  after reading the accepted findings yourself. It is the human override:
  an AI agent can set it too, so set it for one commit only and never leave
  it in your shell profile. A staged secret file still blocks.

  A loosened import rule (RIP-B2) needs no note either: --accept-reviewed is
  enough. A rule that does not work (RIP-B3) cannot be accepted; fix the rules
  file.

RIP-S4 looks for keys of a known shape in every text file. In a file with no
other rules, a note counts only if it matches a finding, so documentation can
quote it.

If the repository has a rip-rules.toml, imports in changed Python, TypeScript
and JavaScript files are checked against it: RIP-B1 is an import that a rule
forbids and that is new in this commit, RIP-B2 a rule that was loosened, RIP-B3
a rule that does not work.
See `rip boundaries --help`.

These checks catch common forms only. A staged secret file (.env, keys) is
never read, and always blocks the commit.

What a change may have broken (never in the hook):
  rip review --staged --impact also lists the places that use something you
  removed, or that call something that now has to be called differently, and
  that this change did not update. It looks at the staged version of every
  tracked Python, TypeScript and JavaScript file, for up to 30 seconds. It shows
  names, paths and lines, at most 20 lines; --impact=all shows everything, with
  the uses of what changed inside only. With --json, "impact" always holds
  everything.
  The list can miss a place, and it never blocks or changes the exit code. If it
  fails, a line on standard error, or "impact_error", says so.

Asking a model (never in the hook):
  rip review --staged --ask-model also asks the configured review model to
  describe the staged changes and to name possible problems. It sees only the
  staged changes, and it can be wrong: each line points at the code it rests
  on, so check that code. Its possible problems are hidden by default,
  because in RIP's tests the model raised them on many correct changes too:
  --all shows them all, each with its second look's verdict. If no review
  model is set, the primary model is used only when it runs on this machine.
  The opinion never blocks a commit.

  With --json the report and the opinion are one document. If the model fails,
  the process exits with 2 while the report's "exit_code" is still 0: the
  failure is in "opinion_error", and the pattern findings stand.

Exit codes: 0 nothing blocks, 1 something blocks, 2 an error or a check that
did not run while nothing blocks (the hook then says so and lets the commit
through), 130 stopped with Ctrl+C. A staged secret file gives 1 even when
another check fails.
"""

BOUNDARIES_EPILOG = """\
rip-rules.toml, at the top of the repository, says which files may not import
which others. `rip boundaries --init` writes one that explains itself.

The rules file is read as it is on disk, so you can try a change before you
stage it. Everything else is read as staged. Files that git does not track are
not looked at. Only Python, TypeScript and JavaScript files are checked.

Acceptance notes do not count here. For a lasting exception, add the file to
the rule's "except" list.

Exit codes: 0 every rule holds, 1 a rule is broken, 2 there is no rules file, it
has a problem or no active rule, a file that a rule is about could not be read,
or the TypeScript parser could not load. An import that cannot be followed, and
a file that was read only in part, are listed and change nothing.
"""
