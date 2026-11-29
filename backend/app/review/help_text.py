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

These checks catch common forms only. A staged secret file (.env, keys) is
never read, and always blocks the commit.

Exit codes: 0 nothing blocks, 1 something blocks, 2 an error.
"""
