# Fresh attack: adjudication, round <N>: <the goal line>

- Folder: `<state dir>/fresh-attack/<repo>/<date>-<slug>[-rN]/` (outside the repo) · Brief: `brief.md` (phase 1) ·
  Claims: `claims.md` (phase 2) · Report: `REPORT.md` · Date: <YYYY-MM-DD>
- Reviewer: a NEW agent with no part in the work, which saw no earlier round. Prompt was the brief's path only.
- Fingerprint in the brief: `<…>` · fingerprint now (`brief.py --fingerprint …`): `<…>`. If they differ, name the
  findings that were checked against the older tree and re-read each against the current one.
- `git --no-optional-locks status --short` the moment the reviewer returned, before reading its findings:
  `<paste>` (must match the tree it was given; anything new is the reviewer writing where it was told not to).

## Findings

Every row is verified by the builder BEFORE anything is fixed. Nothing is folded on the reviewer's word.

| # | Sev | Finding (the reviewer's words, one line) | Verified how | Category | Fix (file:line) | CLOSE or RELOCATE · what the fix newly introduces | Re-attacked? |
|---|---|---|---|---|---|---|---|
| 1 | BLOCKING | | re-ran `probes/…`: <real output> | | | CLOSE · <…> | round <N+1>: held / reopened as # |

- **Verified how** is one of: re-ran the reviewer's probe (output) · wrote my own probe (output) · read `file:line` in the
  CURRENT tree · a query (row count) · **not verified** (why; nothing was folded for it).
- **Category** names the class this finding is one member of. Fix the category, not the instance: the fix is written
  for the class and tested on a member the reviewer did NOT name. Say which.
- **CLOSE or RELOCATE**: does the fix remove the harm, or move it somewhere else? Every fold also says what it newly
  introduces. A fold is not a closure until a later fresh round has attacked it.

## Dismissed (on evidence only)

| # | The reviewer said | Disproved by (query, run or `file:line`, with its real output) |
|---|---|---|

A downgrade of a BLOCKING needs the mechanism re-derived by the builder, not a skeptic's opinion: skeptics have talked
real blockers down before.

## Held, unproven, not reached (from the report)
- Held:
- Unproven, and what the builder did about each:
- Not reached, and what the builder did about each:

## Mutants
| Mutant | Planted? | Killed by (named check) / survived (and why) |
|---|---|---|

## Checks the builder re-ran after the fixes
`<command>` → `<real last lines>`

## Stop rule
Round <N>: blocking <a> · major <b> · minor <c>.
- [ ] 0 blocking and 0 major in a round whose target included the latest fixes → **stop**.
- [ ] Otherwise → round <N+1>: a NEW reviewer, its target the folds above
      (`brief.py --round <N+1> --fixes fixes-r<N>.txt`, same --base, --goal and --slug; it writes `…-r<N+1>`).
- [ ] Round 3 still has a blocking or major → **stop folding and escalate** to the person who owns the change, with
      this file. No fourth round unless they ask for one narrow extra round with a hard stop.
- Accepted by the owner (a finding left open, their word only, never the builder's): `#<n>` · their words quoted ·
  where they said it.
- Minor folds after the final round: [ ] given a narrow fresh pass (one new reviewer, the folds only) · [ ] left unfolded
  and logged as owed: <…>. Nothing that was folded after the last attack ships unattacked.

`fixes-r<N>.txt` (the next round's input): one line per fold, `#<n> <the original harm> → changed: <what, file:line>`.
No verdict words ("fixed by", "verified", "LGTM"): brief.py refuses them, because the next reviewer must not be told it works.

## Sign-in and security (only when the brief flagged it)
- Second-opinion judge ruling: `RULING.md` · first line: `RULING: SAFE | UNSAFE` · or: no judge used (say why)

## Goes to the owner
- [ ] nothing · [ ] money: <…> · [ ] the judge ruled UNSAFE: <…> · [ ] a finding nobody can fix: <…>

## Not measured
<every number or behavior this adjudication rests on that nobody ran>
