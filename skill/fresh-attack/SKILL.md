---
name: fresh-attack
description: Before a non-trivial change is committed, a fresh reviewer agent with no part in the work tries to break it, given the code and the evidence, never the builder's conclusion. `brief.py` writes a two-phase brief from the git diff (read-only; output kept outside the repo). Phase 1 has the goal in one line, the changed files, the repo's checks, attack lenses picked by file kind, path and content (database, sign-in and permissions, money, screens, background jobs, private data, code paths), the guards the change removed, and mutants to plant. Phase 2 (`claims.md`, opened only after phase-1 findings) has the builder's claims, every one marked unverified. A verdict where a plain line belongs is refused. The builder verifies every load-bearing finding before fixing, fixes by category, and the next round attacks the fixes; at most three rounds. For sign-in and security changes, an optional second-opinion judge rules SAFE or UNSAFE. Use when a non-trivial change is about to be committed; for every migration, sign-in, security, money or private-data change; before a recommendation that touches money, private data or something hard to undo; or when someone says "attack it", "fresh review", "try to break it", "re-attack the fixes". NOT for a typo or copy-only change, or a design question with no code or evidence yet.
---

# fresh-attack: someone who didn't build it tries to break it

**Why it exists.** The builder is blind to their own design in a way no amount of care fixes. A reviewer that never
saw the design, given the code and told to break it, finds what green test suites miss. Patterns this skill encodes:

- **Fresh eyes on the fixes, not just the change.** A fix is new code that nobody has attacked yet, so the defects
  left after a review tend to live in the fixes. The next round aims there.
- **A brief states only checked facts.** One unchecked line in a brief can steer the reviewer away from the real risk,
  so the builder's claims are kept out of phase 1 entirely.
- **Reviewers are wrong too.** A confident finding is still a claim, so the builder reproduces every finding before
  folding it.
- **Fix the category, not the instance.** A fix that covers only the reported case is easy to walk around.

## Who does what

| Role | Who | Never |
|---|---|---|
| Writes the brief, verifies findings, fixes, adjudicates | **the builder** (the session that owns the change) | gives the reviewer its conclusion; folds a finding it didn't verify |
| Attacks | **a NEW agent** with no part in the work and no earlier round seen. Use your strongest model. | edits the repo; spawns agents; touches a real account |
| Rules on sign-in and security (optional) | **a second-opinion judge**: another fresh agent, any model you choose, after the last round | does the attack, writes code, runs probes |
| Decides money, accepts open findings | **the person who owns the change** | gets asked to pick between technical fixes |

## 1. Write the brief

```bash
FA="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/fresh-attack"
python3 "$FA/brief.py" --repo <repo> --base <ref> --goal "<one line: what the change is meant to do>" \
  [--kind code|migration|signin|ui|money|jobs|private-data] [--claims claims.txt] [--read docs/decisions/0NN-x.md] \
  [--check "npm run smoke"] [--slug short-name]
```

- **The goal line is the requester's, not the builder's.** Take it from the task or the person who asked. The brief
  tells the reviewer that code comments, commit messages, test names and prose files are the builder's words, not
  evidence.
- **No `--head`** means the working tree: everything since merge-base(base, HEAD), committed or not, plus untracked
  files, because this runs *before* the commit. `--head <ref>` compares committed history only.
- **Lenses** are picked by kind, by path, and by **content**: every changed file is read, and every removed line, for
  sign-in and permission signals (token, session, auth, role, permission, invite, password, scope, origin, guard,
  cookie, JWT, magic link, an `org_id`/`team_id` filter), **ownership** signals (`user_id`, `owner_id`, `created_by`,
  an owner comparison, `notFound()`, `forbidden`, a 401/403/404 return), and money signals (Stripe, price, checkout,
  entitlement, seat, billing, invoice, subscription, payment, charge, refund, amount, cents, plan, trial, coupon,
  discount, fee, payout). A deleted tenant or owner filter is a sign-in change. Two lenses are always on:
  completeness, and claims-and-evidence. The others: database change, sign-in and permissions, money, screens,
  background jobs, private data and consent, code paths, and the fixes (round 2 on). The sign-in lens fires on most
  code files on purpose: the lens only aims the reviewer.
- **Two phases.** `brief.md` (phase 1) carries the goal, files, checks, lenses, the guards the change removed and the
  mutants, and **no builder claims**. `--claims` (one per line, `[checked: how]` allowed) goes to `claims.md`
  (phase 2): every line marked "unverified: disprove", a `[checked: …]` shown as the builder's say-so, a verdict
  labeled as an opinion. Nothing is stripped. The reviewer opens it only after writing its phase-1 findings.
- **The money STOP** (exit 3, stderr `STOP: payment code changed`) fires only when a **changed line** (added or removed,
  in a code file, not a test) is payment code: a Stripe call, object, key or id; a payment/setup intent or checkout
  session; price or amount arithmetic or a literal price; a billing, subscription, invoice, payment, entitlement,
  price, plan or coupon table; a charge/refund/payout call; or any changed line of a payment webhook handler. Or
  `--kind money`. A money path or file alone picks the lens, not the STOP. On a STOP, the reviewer reports only, and a
  person signs off on the payment change.
- **Verdicts are refused, not stripped**, where a plain line belongs: a `--goal`, a `--fixes` line or a `--check` that
  reads as a verdict exits 2 and asks for a plain line. The category, not a word list: certainty ("100% sure",
  "totally safe"), risk ("no risk", "zero exposure", "can't break"), review status ("reviewed and approved"), a ruling
  label ("SAFE:", "[OK]", "Verdict: pass"), praise ("works perfectly", "good to go", "ready for production"), plus
  "LGTM", "airtight", "all tests green". Plain facts ("the owner path works", "returns 404") pass.
- **`--read`**: the ADRs, specs or roadmap item that govern the change, by path. A missing path is marked in the brief.
  Never paste your summary of a decision: point at the decision.
- **Output goes outside the repo, always.** Default `${XDG_STATE_HOME:-~/.local/state}/fresh-attack/<repo>/<date>-<slug>[-rN]/`.
  `$FRESH_ATTACK_HOME` replaces the `…/fresh-attack` root; `--out DIR` names the folder outright. The folder holds
  `brief.md`, `claims.md`, `probes/` and a `.fresh-attack` marker. An output folder inside the repo is **refused**, and
  so is any `.fresh-attack` marker inside the repo (tracked, untracked or ignored): a committed marker could otherwise
  hide code from the brief. Write-once: `--round 2` makes `…-r2`.
- **Exit:** 0 written · **3 written with the money STOP up** · 2 refused. Read the stderr lines (`FP-IGNORE:`, `STOP:`,
  `JUDGE:`, `WARN:`) before you go on.
- The brief carries the change's **fingerprint**, so the reviewer and you can both tell if the tree moved mid-attack.
  It hashes each changed path's content: a file's bytes, a symlink's target, a submodule's commit. A path it cannot
  read is refused, never hashed as a placeholder.
- **`--fp-ignore`** (or `$FRESH_ATTACK_FP_IGNORE`): by default every changed path counts. If you keep notes files and
  want to edit them in the same commit (a roadmap tick, a changelog line), pass a regex such as
  `'^(ROADMAP|CHANGELOG)\.md$'`. A path it matches is refused (exit 2) unless all three hold:
  1. it is a notes file (`.md`, `.markdown`, `.txt`, `.rst`);
  2. it is not a name that tools, builds or agents read (`requirements*.txt`, `constraints*.txt`, `CMakeLists.txt`,
     `SKILL.md`, `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `*.prompt.md`, `robots.txt`-style web files, anything under
     `prompts/` or `templates/`);
  3. no non-notes file in the reviewed tree contains its file name (a plain text search).

  The check runs when the brief is written, whenever the fingerprint is taken, and at `--judge`. The active setting
  and its source are printed on every run (stderr `FP-IGNORE:`), and the value is recorded in the brief, so the
  reviewer and `--judge` use exactly the same one. What it still cannot see: a notes file read by a path built at
  runtime (`readFile(dir + "/" + name)`), by a tool outside the repo, or under a name not on the list above. Keep the
  setting to files you know nothing reads.

Read the brief once yourself before sending it. Never hand-edit a claim or a verdict into `brief.md`; claims belong in
`claims.md`, through `--claims`.

## 2. Send the reviewer

One new agent, your strongest model, and a prompt that is the brief's path and nothing else:

```
Agent(description: "fresh attack r1", subagent_type: "general-purpose",
      prompt: "Read <abs path>/brief.md in full and do what it says. Write your report to <abs path>/REPORT.md and return it.")
```

No "here's what I built", no "I think X is fine", no list of what you already checked: that is `claims.md`'s job, in
phase 2.

## 3. Verify every load-bearing finding yourself

1. **Before reading the findings**, run `git --no-optional-locks status --short` in the repo. Anything new is the
   reviewer writing where it was told not to.
2. Run `brief.py --fingerprint …` (the command is in the brief). If it changed, re-read every finding against the
   current tree: the reviewer read a photograph.
3. For each BLOCKING and MAJOR: re-run its probe, or write your own, or read the cited `file:line` in the current tree.
   Paste the real output into the adjudication. A finding you can't reproduce is **not folded**; it goes under
   "Dismissed" only with the evidence that disproves it, or stays open as "not verified".
4. A downgrade of a BLOCKING needs you to re-derive the mechanism. Skeptics talk real blockers down.

## 4. Fix the category, then fill the adjudication

For each verified finding: name its category, write the fix for the category, and test it on a member the reviewer
didn't name. When three findings are three costumes of one rule, fix the rule, not three doors.

Copy `templates/adjudication.md` to the round's folder as `ADJUDICATION.md`. One row per finding:
**finding → verified how → category → fix → CLOSE or RELOCATE, and what the fix newly introduces → re-attacked?**
Then re-run the repo's checks yourself and paste the last lines. Write `fixes-r1.txt` for the next round: one line per
fold, `#n <original harm> → changed: <what, file:line>`, no verdict words.

## 5. The last pass is aimed at the fixes

```bash
python3 "$FA/brief.py" --repo <repo> --base <same base> --goal "<same goal>" --round 2 \
  --fixes <round-1 folder>/fixes-r1.txt [same --kind / --read]   # writes …-r2
```

A **new** reviewer, never the one from round 1, and never one that saw any earlier round. Its brief adds the fixes
lens: re-derive each original harm and route around the fix; CLOSE or RELOCATE; does it cover the category?

**Stop rule:**
- A round with **0 blocking and 0 major**, whose target included the latest fixes: **stop**.
- Otherwise, fold (steps 3 and 4) and run the next round at the fixes.
- **At most 3 rounds.** If round 3 still has a blocking or major, stop folding and take the adjudication files to the
  person who owns the change, in one plain line: what the change is for, the open finding, what happens if it ships.
- Minors from the final round: either give their folds one narrow fresh pass (one reviewer, those folds only), or
  leave them unfolded and log them as owed. **Nothing that was folded after the last attack ships unattacked.**
- A BLOCKING or MAJOR left open ships only if the owner accepts it by name, in their own words, recorded in the
  adjudication's "Accepted by the owner" list. The builder never accepts their own finding.

## 6. Optional: a second-opinion judge for sign-in and security

When the brief carries the banner **"SIGN-IN / SECURITY: a second-opinion judge rules on this change"** (stderr
`JUDGE:`), you can have a separate fresh agent rule SAFE or UNSAFE after the last round. That covers any change TO
sign-in, auth or permissions (kind `signin`, a sign-in path, or changed lines that carry a sign-in or permission
signal, added or removed), and any policy, RLS, grant, revoke or SECURITY DEFINER change. A file that merely mentions a
session gets the sign-in lens, not the flag.

The judge should be a different agent from every attacker, on any model you trust for judgment (a different model from
the attacker gives a truer second opinion). It reads; it does not attack, fix or run probes.

After the last round, **commit**, then:

```bash
python3 "$FA/brief.py" --judge <any round's folder>     # writes judge-brief.md in the LAST round's folder
Agent(description: "security ruling", subagent_type: "general-purpose",
      prompt: "Read <abs path>/judge-brief.md in full and do what it says.")
```

`--judge` refuses unless the tree is clean and the committed change (read from the commit itself, not from the files
on disk) is byte-for-byte what the last round attacked
(same fingerprint; only notes files named by the brief's `--fp-ignore` setting may differ, and that setting is printed),
then prefills `Commit: <full sha>` and `Base: <the merge-base the rounds compared from>`. The judge
writes `RULING.md`: line 1 exactly `RULING: SAFE` or `RULING: UNSAFE`, lines 2 and 3 the `Commit:` and `Base:` lines
kept exactly as given, so a shipping script can check that the ruling covers exactly the range it is about to push.
If the judge can't tell without a probe, it rules UNSAFE and names the probe.

- **SAFE**: proceed. Note the ruling where you log decisions.
- **UNSAFE**: if the open finding can be fixed, fix it, run one more fresh round at that fix, and ask the judge again
  (this counts toward the three rounds). If it can't be fixed, or a second ruling is still UNSAFE, it goes to the owner.

## 7. A recommendation, not a diff

For a recommendation that touches money, private data or something hard to undo, there may be no diff. Copy
`templates/brief.md` and fill it by hand: the question, the options (not which one you picked), the evidence with how
each piece was checked, and what each option would make hard to undo. The reviewer's job is to break each option. Same
verification, same adjudication.

## What goes to the owner

A change that touches **money**, a judge's **UNSAFE** ruling, a finding **nobody can fix**, or a blocking or major
still open after the last round. Everything else is the builder's to decide, fix and log. Never ask the owner to choose
between technical fixes.

## Never

- Give the reviewer your conclusion or your summary; "I already checked X" goes in `claims.md` only.
- Let a worker's or a reviewer's report stand for a check. Re-run it.
- Reuse a reviewer that saw an earlier round as the "fresh" one.
- Fold a finding you didn't verify, or dismiss one without evidence.
- Ship a fold that post-dates the last attack.
- Put a claim or a verdict in `brief.md`.
- Let a reviewer test against a real (production) account or a real person's data. Made-up accounts only.
- Hand the judge the attack itself.

## Known limits

- The signals are pattern-matchers. A sign-in, ownership or payment change written with names none of them know (a
  helper called `canSee()`, a price held in `const k = 12`) gets no lens, no judge flag and no STOP from the content
  rules. `--kind signin|money` is the builder's backstop, and the reviewer's completeness lens the last one.
- The judge flag is broad on purpose: a `userId` passed through any changed line raises it.
- The money STOP also fires on payment code in scripts and seeds, and on a changed line that only reads a Stripe env
  key. Those are real payment surfaces, so they stay.
- The verdict refusal reads the goal, fix lines and checks; it cannot read intent. A determined builder can still word
  a verdict it doesn't know. That is why the goal line is the requester's and the brief says the builder's words are
  not evidence. Comments and commit messages are labeled, not scanned or stripped.
- A changed line that only *starts* with a comment marker is skipped whole, so `/**/ await stripe.refunds.create(...)`
  raises no STOP. A file whose name git quotes (a quote, backslash or space in the name) loses its changed-line
  signals. Live code under a test-looking path (`src/routes/specs/download.ts`) or in `.mdx` gets no money or judge
  signals.
- The fingerprint covers a submodule's commit, not uncommitted edits inside the submodule.
- Lens wording leans toward web apps with a SQL database (row-level security, grants). The structure works for any
  stack; the reviewer adapts the lens to what it finds.

## Cost

An estimate, not measured on your code: one attack pass with a strong model is roughly 100K to 200K tokens. Three
rounds plus a judge: a few hundred thousand. Use it where a defect would cost more than that.

## Files

- `brief.py`: writes the brief (`--fingerprint` prints the change's hash, `--judge` writes the judge's brief,
  `--help` lists every flag).
  Python 3 standard library only; read-only git.
- `templates/`: `brief.md` (phase 1), `claims.md` (phase 2), `adjudication.md` (the builder's record of each round),
  `judge-ruling.md` (what the judge reads).
- `test_brief.py`: offline tests on throwaway git repos. Run `python3 test_brief.py` after any change.
