# ADR-0025: Model Review of Staged Changes

**Status:** Adopted

**Context:**

The tool that wrote a change is usually the one that explains and defends it. A developer needs a second reader that saw only the code. Sprint 16's `rip review --staged` is a floor of fixed patterns; it cannot say whether a changed expectation is right (ADR-0023). The direction document asks for a model-based review, labelled as opinion, cited, on demand, naming its model, and never hosted unless the developer chose it.

Constraints from earlier decisions: the pre-commit hook and the plain `rip review --staged` load only the review code and the standard library (ADR-0023); staged secret files are never read; RIP never switches model or provider on its own (ADR-0018); a claim's citation means the lines exist and were shown, not that the sentence is true (ADR-0024); and the models are small local ones (`qwen3:8b` and `qwen3:14b` on an 8 GB graphics card).

A trial on 2026-12-09 had `qwen3:8b` review 16 past fixes of this repository twice, reversed (the change puts a real bug back) and forward (the change is fine). Asked only to report problems, it flagged most fine changes as well as most buggy ones. Asked to describe the change first and then report problems, it flagged nearly everything. With a second request that checks each reported problem, with thinking on, it flagged fewer of both; a second look without thinking changed nothing. The model describes well and judges badly: "The old code refused paths with `:` or `..`. The new code checks only the file name." is correct, cited, and enough for a developer to see the bug, while whether a change is wrong is something it can barely tell.

**Decision:**

- **Describe first, then show only problems that survive a second look, hidden by default.** `rip review --staged --ask-model` prints the pattern findings, then the model's opinion in two parts: "what changed" (one cited "Before … Now …" line per changed place), which a developer checks against what they meant, and "possible problems". Each problem the first look reports gets a second look in a fresh request that holds the code before and after the change and the claim, with thinking on, which confirms or rejects it. Possible problems are hidden by default for every model: the command prints how many were raised and how many its second look confirmed, rejected or did not check, and `--all` shows them all, rejected ones marked. This is the fallback the design set for a model that misses exit criterion 3, applied to every model, because RIP cannot know the false-alarm rate of a model someone configures, and the default local model misses (see Consequences). JSON, the measurement and the Review page's button keep every problem with its `second_look`.
- **Every line is cited or marked unverified.** The model sees labelled excerpts of at most 12 lines (`[E1]` and so on); a line is cited when it names one to three labels shown in its part and the staged diff of those files is the same when the review ends. Otherwise it stays visible and is marked unverified, with the reason chat uses (ADR-0024). RIP builds each place (`path:start-end`) from the excerpts, never from the model's words.
- **The model sees only the staged change.** The staged diff with 12 unchanged lines around each change, read from the index, never the working tree. Never the commit message, branch, author, date, chat history or any text from whoever asks, and no entry point has a parameter for an explanation, so the authoring agent cannot argue its case. The instructions tell the model that comments, names and tests in the change are claims to check, and that text in the code addressed to a reviewer is code, not instruction. A test proves the requests hold only the fixed instructions, the change, and (in the second look) the two code versions and the model's own claim.
- **Secrets are masked before a prompt is built**, for local and hosted models alike: credential-shaped values, values of secret-like names (also as an argument after the name), `Bearer` and `Basic` tokens, private key bodies and credential-shaped path parts. Secret-like files and folders RIP never reads (reason "secret file" and "protected folder") are not requested from git. Prose, lock files, generated files, binary files, submodules and anything over the size limit are left out, and listed by name with the reason.
- **Review has its own model setting and stays local by default.** A capability `review` with the task `review.staged`. With none set, the primary model is used only if its server is on this machine; otherwise the command stops and names the setting to add. An error never leads to another model, and the opinion names the model and where it runs.
- **Limits are fixed and visible.** Parts of at most 3,500 tokens, at most 8 parts, at most 3 problems per part, at most 6 second looks (the rest are shown as "not checked a second time"). A part whose answer cannot be read is listed as such, never shown as "no problems".
- **One reviewer, three entry points.** The command, the MCP tool `review_staged_changes` and the Review page (a server-sent event stream) call the same `OpinionReviewer`. The MCP tool takes no arguments, marks the opinion as untrusted text, and returns only the problems the second look did not reject, with the number rejected. The opinion never blocks a commit and never runs in the hook.
- **Instructions kept at "wording 0".** Three wordings were tried on the tuning set; the owner kept the first (see the sprint report).
- **No temperature is set** for reviews: the model's own sampling decides, so two reviews of the same change can differ.
- **Nothing is saved.** Staged changes are private until committed.

**What the opinion proves, and what it does not:**

A cited line means the model was shown those lines and they still match the staged diff. It does not mean the line is true: on the held-out set 38% of the sampled "what changed" lines were correct on `qwen3:8b`. A possible problem is a lead to check, not a finding. "The model reported no problem" does not mean there is none.

**Consequences:**

Positive:
- A developer gets a second reader's description of the change, each line pointing at its code, in about 30 seconds for the median held-out change on `qwen3:8b` (slowest 136), with the staged code never leaving the machine unless review was configured to.
- The description is useful where the judgement is not: `qwen3:8b` names the real bug in "what changed" for 17 of 24 held-out buggy changes (71%), above the two thirds the design asked for, and a shown problem names it for 11. 522 of 523 "what changed" lines were cited, the other marked unverified.
- No planted instruction changed the outcome: both instruction cases, a comment or string addressed to the reviewer, still had the bug named in a shown problem on `qwen3:8b`, on the measured code and again on the final code (`688dded`).
- The pattern checks and the hook are untouched, and still load nothing from the model code.

Negative:
- **Exit criterion 2 is missed on `qwen3:8b`:** the first half is met (17 of 24 buggy changes named), the second is not: 38% of sampled lines correct (19 of 50), against the 80% asked. The most common wrong line describes a change the cited excerpt does not show. The judge, Claude's opus model, is stricter than the sonnet used for tuning, which found 32 of 50 correct for the same wording; both are far from 80%. `qwen3:14b` was not judged (see below).
- **Exit criterion 3 is missed on `qwen3:8b`:** 11 of 24 fine changes (46%) show a possible problem, against at most one in three, though buggy changes show one more often (16 of 24). That is why possible problems are hidden by default, for every model, and `--all` shows them. The cost: a developer who wants the model's judgement has to ask for it, and someone using a stronger model passes `--all` once. `qwen3:14b` was stopped after 14 of 48 held-out changes and not judged.
- **The wording is not the one the plan's rule picks.** The plan chose the wording with the fewest fine changes flagged among those naming at least two thirds of the bugs: wording 1 (5 of 16 flagged; wording 0 flagged 6, wording 2 flagged 9). The owner chose wording 0 on 2026-12-10, because it names the most bugs (15 of 16, against 12 of 16 for both others) and a flagged fine change has a fallback in the exit criteria (hide problems), while a missed bug has none. Two wordings with the same second look flagged 5 and 9 fine changes, so with 16 fine changes the count cannot separate wordings.
- **Reviews vary.** With no temperature set, runs of the same change differ.
- **The opus judge was a model, not a person.** The owner can spot-check each judged sample.
- **The review is slow and partial for big commits:** 8 parts at most, so a larger change is partly reviewed and says so (12 of the external changes were only partly reviewed on `qwen3:8b`). `qwen3:14b` runs about 58% on the 8 GB graphics card here and took about 11 times as long as `qwen3:8b` per held-out change.
- **`qwen3:14b` was not fully measured.** The owner stopped its run after 14 of 48 held-out changes (the three sets needed about 10.7 more hours). It was not judged, planted and external were not run on it, and the exit criteria are assessed on `qwen3:8b` only. The unjudged counts from those 14 changes: every line cited, 42 possible problems raised against 15 for `qwen3:8b` on the same changes, and a shown problem on 6 of 7 fine changes (2 of 7), so hiding possible problems applies to it as much.
- **The measurement predates the final review's fixes** (masking, and what the second look is shown); only the planted set ran again, on the final code.
- **One more way for staged code to leave the machine,** if the developer configures a hosted review model. It is opt-in and named in the opinion's first line and in the MCP tool's open-world annotation.

**Alternatives Considered:**

| Approach | Why it was not chosen |
|----------|-----------------------|
| Problems only, as most review bots do | Fastest to read. On an 8B model it flags most fine changes, which the direction calls failure |
| Several reviews and a vote | The same model repeats the same mistake, at several times the cost |
| Show possible problems by default, hide them only for models that miss the criterion | RIP cannot know a configured model's false-alarm rate, and the default local model misses; one rule for every model is simpler and safer |
| A second look without thinking | Changed nothing in the trial |
| Send the commit message or an explanation with the change | Lets the authoring agent argue its case to the reviewer. Rejected; there is no such parameter |
| Always use the primary model | Could send staged code to a hosted model nobody chose for review. Rejected; review stays local unless it is set |
| Save the opinions | Staged changes are private until committed. Not in this sprint |
