"""The text of ``rip review --help``.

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

RIP-S4 looks for keys of a known shape in every text file. In a file with no
other rules, a note counts only if it matches a finding, so documentation can
quote it.

These checks catch common forms only. A staged secret file (.env, keys) is
never read, and always blocks the commit.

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
