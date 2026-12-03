# fresh-attack: let someone who didn't build it try to break it

The agent that wrote the code is the worst one to review it. It knows what it meant, so it reads what it meant. This
Claude Code skill hands the change to a **fresh agent with no part in the work** and one job: break it.

Before you commit anything that matters (a migration, a sign-in change, money, private data), the skill:

- **Writes the attack brief from your git diff.** The changed files, the repo's own checks, the guards the change
  *removed*, and mutants a good test should catch. Attack lenses are picked from what the files actually contain:
  database, sign-in and permissions, money, screens, background jobs, private data.
- **Keeps the builder's opinion out.** Phase 1 has no claims at all. The builder's "I checked X" goes into a sealed
  phase-2 file, every line marked *unverified: disprove*, opened only after the reviewer writes its own findings.
  A goal line that reads like a verdict ("LGTM", "100% safe", "all tests green") is refused outright.
- **Makes the builder verify before fixing.** Reviewers are wrong too. Every finding is reproduced before it is folded.
- **Attacks the fixes.** The next round goes to a brand new reviewer, aimed at the fixes, because that's where the new
  holes are. At most three rounds.
- **Flags payment code.** A changed line that moves money stops the line until a person signs off.
- **Optional second opinion.** For sign-in and security changes, one more fresh agent, on any model you choose, rules
  SAFE or UNSAFE on the exact committed range.

Read-only on your repo. Output lives outside it. Python 3 standard library only.

Built by Jason Cumbers.

## Install

Requires [Claude Code](https://claude.com/claude-code), `git` and Python 3. macOS or Linux.

```bash
git clone https://github.com/jasoncumbers/claude-fresh-attack.git
cd claude-fresh-attack
./install.sh
```

This copies one folder: `~/.claude/skills/fresh-attack/` (or into `$CLAUDE_CONFIG_DIR` if you set it).

## Use

In a Claude Code session, with uncommitted work in front of you:

```
attack this before I commit it
fresh review of the new invite flow against main
try to break the billing change, then re-attack the fixes
```

Or write a brief yourself:

```bash
python3 ~/.claude/skills/fresh-attack/brief.py --repo . --base main \
  --goal "Only the owner can delete a project" --dry-run
```

Briefs and reports go to `${XDG_STATE_HOME:-~/.local/state}/fresh-attack/<repo>/<date>-<slug>/`. Set
`FRESH_ATTACK_HOME` or pass `--out` to put them elsewhere (never inside the repo). `--fp-ignore` (or
`FRESH_ATTACK_FP_IGNORE`) leaves notes files that nothing reads (`.md`, `.txt`, ...) out of the change's
fingerprint; by default nothing is
left out. `--help` lists every flag;
[`skill/fresh-attack/SKILL.md`](skill/fresh-attack/SKILL.md) has the whole loop.

## Uninstall

```bash
./uninstall.sh
```

Old briefs and reports stay in the state folder above; delete it if you want them gone.

## License

MIT. See [LICENSE](LICENSE).
