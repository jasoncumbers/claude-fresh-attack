#!/usr/bin/env python3
"""fresh-attack: write the brief a fresh reviewer gets. Read-only on the repository.

    brief.py --base <ref> --goal "<one line>" [--head <ref>] [--kind K[,K]] [--claims FILE]
             [--fixes FILE] [--round N] [--read PATH]... [--check CMD]...
             [--repo DIR] [--out DIR | --slug SLUG] [--fp-ignore REGEX] [--dry-run]
    brief.py --fingerprint --base <ref> [--head <ref>] [--repo DIR] [--fp-ignore REGEX]
    brief.py --judge <round folder>      after the last round, once committed: judge-brief.md, Commit line prefilled

With no --head, the change is the WORKING TREE: everything since merge-base(base, HEAD), committed or not,
plus untracked files (the skill runs before the commit). --head <ref> compares committed history only.

Output goes OUTSIDE the repository, always: $FRESH_ATTACK_HOME, else ${XDG_STATE_HOME:-~/.local/state}/fresh-attack,
then /<repo name>/<date>-<slug>[-rN]/. --out picks the folder itself and must also be outside the repository. Every
output folder carries a `.fresh-attack` marker, honored only there. Nothing inside the repository is ever left out of the
brief: a `.fresh-attack` marker inside the repository is REFUSED (a committed marker could otherwise hide a folder from
the files, lenses, removed guards, judge flag and fingerprint).

The goal line belongs to whoever asked for the change, not the builder: the brief says so, and says code comments,
commit messages and prose files are the builder's words, not evidence.

Two phases. `brief.md` holds the goal, the files, the checks, the lenses, the removed guards and the mutants, and NO
builder claims. `claims.md` holds the builder's claims, every one "unverified: disprove", and the reviewer opens it only
after writing its phase-1 findings. Nothing is stripped: a goal, a fix line or a check that reads as a verdict
("verified", "LGTM", "airtight", "all tests green") is REFUSED, with a request for a plain line.

Lenses are picked by kind, by path, and by CONTENT: every changed file is read (and every removed line), for sign-in,
ownership and permission signals and for money signals. A deleted tenant or owner filter is a sign-in change. The money
STOP fires only when CHANGED lines touch payment code (Stripe, price or amount math, billing or entitlement tables, a
payment webhook handler), or --kind money: never on file context alone.

Exit: 0 brief written · 3 brief written and the money STOP is up: read stderr · 2 refused (bad ref, nothing changed, a
verdict where a plain line belongs, output or a marker inside the repo, brief.md already there) · 1 unexpected error.
The fingerprint covers every changed path unless --fp-ignore (or $FRESH_ATTACK_FP_IGNORE) names a regex of notes files
(.md .markdown .txt .rst) to leave out. A setting that matches any other changed path is refused, at brief time and at
judge time. The active setting is printed (stderr `FP-IGNORE:`) and recorded in the brief so the reviewer and --judge
reuse it.
Standard library only. Every git call uses --no-optional-locks; nothing here writes to the repository.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "templates" / "brief.md"
CLAIMS_TEMPLATE = HERE / "templates" / "claims.md"
JUDGE_TEMPLATE = HERE / "templates" / "judge-ruling.md"
MARKER = ".fresh-attack"
KINDS = ("code", "migration", "signin", "ui", "money", "jobs", "private-data")
ALWAYS = ("evidence", "completeness")
KIND_LENSES = {
    "code": ("code",),
    "migration": ("migration", "code"),
    "signin": ("signin", "code"),
    "ui": ("ui",),
    "money": ("money",),
    "jobs": ("jobs", "code"),
    "private-data": ("private-data",),
}
LENS_ORDER = ("fixes", "money", "signin", "migration", "private-data", "jobs", "code", "ui", "completeness", "evidence")


def state_home() -> Path:
    """Where briefs and reports live: $FRESH_ATTACK_HOME, else ${XDG_STATE_HOME:-~/.local/state}/fresh-attack."""
    env = os.environ.get("FRESH_ATTACK_HOME")
    if env:
        return Path(env).expanduser()
    return Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser() / "fresh-attack"


# ---- signals ---------------------------------------------------------------------------------------------------
RX = {
    "migration": r"(^|/)migrations?/|migrat(e|ion)|\.sql$|(^|/)schema\.prisma$|(^|/)supabase/seed",
    "signin": (r"auth(?!or)|sign-?in|sign-?up|log-?in|log-?out|session|oauth|passkey|webauthn|totp|mfa|2fa|"
               r"(^|[/_.-])otp([/_.-]|$)|magic-?link|password|token|jwt|invite|role|permission|scope|origin|guard|"
               r"csrf|cookie|(^|/)account/|(^|/)admin/|(^|/)orgs?/|(^|/)teams?/|tenant|member|"
               r"(^|/)(middleware|proxy)\.(ts|js|mjs)$"),
    "money": (r"stripe|billing|payment|checkout|invoice|subscription|payout|refund|pricing|price|charge|plaid|"
              r"entitlement|seat|upsell|coupon|discount|(^|[/_.-])ach([/_.-]|$)"),
    "ui": r"\.(tsx|jsx|vue|svelte|css|scss|html|swift)$|(^|/)(components|screens|views|ui)/",
    "jobs": r"(^|/)(workers?|jobs?|cron|queues?|tasks)/|cron|inngest|pgmq|(^|/)trigger/",
    "consent": r"consent|opt-?out|unsubscribe|do-?not-?(call|text|contact)|(^|[/_.-])dnc([/_.-]|$)",
    "secrets": r"(^|/)\.env|secret|credential|\.pem$|\.p12$|id_rsa|(^|[/_.-])pii([/_.-]|$)|privacy",
    "code": r"\.(ts|tsx|js|jsx|mjs|cjs|py|sql|go|rb|rs|swift|kt|java|php|sh)$",
}
PATH_RULES = (
    ("migration", RX["migration"]),
    ("signin", RX["signin"]),
    ("money", RX["money"]),
    ("ui", RX["ui"]),
    ("jobs", RX["jobs"]),
    ("private-data", RX["consent"] + "|" + RX["secrets"]),
    ("code", RX["code"]),
)
CODE_FILE = re.compile(RX["code"], re.I)
PROSE_FILE = re.compile(r"\.(md|mdx|txt)$", re.I)
# Content signals, read from whole changed files and from removed lines.
SIGNIN_CONTENT = re.compile(
    r"token|session|auth(?!or)|\broles?\b(?!\s*=\s*[\"'{])|permission|invite|password|passwd|"
    r"email[_ ]?change|change[_ ]?email|\bscopes?\b|\borigin\b|guard|cookie|jwt|magic[_ -]?link|csrf|oauth|"
    r"sign[_ -]?(in|up|out)|log[_ -]?(in|out)|\btotp\b|passkey|"
    r"\b(org|team|tenant|account|owner|workspace)_?id\b|\b(org|team|tenant|workspace)s?\.id\b", re.I)
# Ownership: who owns a row, and the not-found / forbidden answer a stranger gets. A removed owner filter is as much a
# sign-in change as a removed tenant filter.
OWNERSHIP = re.compile(
    r"\b(user|owner|creator|author)_?(user_?)?id\b|"
    r"\bcreated_?by\b|\bcreatedBy\b|\.owner\b|\bowner\s*(===?|!==?|\bis\b)|[\"']owner[\"']\s*[,)]|\bnot_?found\s*\(|\bnotFound\s*\(|\bforbidden\b|\bunauthori[sz]ed\b|"
    r"\b(status|statusCode)\s*[:=(,]\s*40[134]\b|\.status\(\s*40[134]\b|\b(return|throw|abort|raise)\b[^\n]*\b40[134]\b",
    re.I)
MONEY_CONTENT = re.compile(r"stripe|\bprices?\b|pricing|checkout|entitlements?\b|\bseats?\b|billing|invoice|"
                           r"\bsubscriptions?\b|payment|\bcharges?\b|refund|payout|upsell|\bamounts?\b|amount_|Amount\b|"
                           r"\bcents\b|_cents\b|Cents\b|\bplans?\b|plan_id|\btrial|\bcoupons?\b|\bdiscounts?\b|\bfees?\b",
                           re.I)
# The money STOP: a CHANGED line that is payment code. A Stripe call or object, a payment/checkout/setup intent, price
# or amount arithmetic, a billing or entitlement table, a charge/refund/payout call. "Entitle" in prose or a realtime
# `subscribe` is not payment code.
_MONEY_WORD = r"(price|amount|cents|subtotal|total_?amount|fee|discount|coupon|payout|refund|tax_?amount|unit_?amount)"
_MONEY_END = r"(s|_?cents|_?usd|_?total|_?amount|_?id)?\b"
_MONEY_TABLE = (r"(billing\w*|subscriptions|invoices?|invoice_\w+|payments?|payment_\w+|entitlements?|charges|refunds|"
                r"payouts|prices|price_\w+|plans|coupons|discounts|checkout_\w+)")
MONEY_STOP = re.compile(
    r"\bstripe\s*(\.\s*[a-z_]|\(|\[)|\bnew\s+Stripe\b|[\"'`]@?stripe[\"'`/]|@stripe/|\bstripe_\w+|\bstripe(Id|Customer|Price|"
    r"Subscription|Account|Client|Session|Event|Key|Secret|Webhook)\w*|\.stripe\b|\bSTRIPE_\w+|payment_?intent|PaymentIntent|setup_?intent|SetupIntent|checkout_?session|CheckoutSession|"
    r"\b(charges|refunds|payouts|transfers|subscriptions|invoices|prices|customers)\.(create|update|del|cancel|capture|pay|"
    r"finalize|retrieve|list)\b|"
    r"\w*" + _MONEY_WORD + _MONEY_END + r"\s*([*+%]=?|\s[-/]=?\s)\s*[\w(.]|[\w)\]]\s*([*+]|\s[-/]\s)\s*[\w.]*" + _MONEY_WORD + r"|"
    r"Math\.(round|floor|ceil)\([^)\n]*" + _MONEY_WORD + r"|"
    r"\b\w*" + _MONEY_WORD + _MONEY_END + r"\s*[:=]\s*-?\d|"
    r"\b(from|into|update|join|table|references)\s+[\"'`]?(public\.)?" + _MONEY_TABLE + r"\b[\"'`]?|"
    r"\.from\(\s*[\"'`]" + _MONEY_TABLE + r"[\"'`]", re.I)
WEBHOOK_PATH = re.compile(r"webhook", re.I)
PAYMENT_CONTEXT = re.compile(r"stripe|payment|checkout|invoice|billing|refund|payout", re.I)
SECURITY_SQL = re.compile(r"create\s+policy|alter\s+policy|drop\s+policy|row\s+level\s+security|security\s+definer|"
                          r"\b(grant|revoke)\s+(select|insert|update|delete|execute|all|usage)\b", re.I)
# Real tests. Scripts, seeds, smokes and fixtures are NOT tests: they run against data, so they keep their signals.
TEST_ONLY = re.compile(r"(^|/)(tests?|__tests__|specs?|e2e)/|\.(test|spec)\.|(^|/)test_[^/]*\.py$|_test\.(py|go)$", re.I)
GUARD = re.compile(r"^\s*(if|elif|else\s+if|unless|guard|when)\b|\b(raise|throw|abort|deny|reject)\b|"
                   r"\b(grant|revoke)\s+(select|insert|update|delete|execute|all|usage)\b|create\s+policy|"
                   r"\busing\s*\(|with\s+check|row\s+level\s+security|security\s+definer|\bassert\b|"
                   r"auth\.uid\(\)|\.eq\(\s*[\"'](\w+_)?(org|team|tenant|account|owner|user|workspace)_id|"
                   r"\.eq\(\s*[\"']created_by|"
                   r"\b((org|account|tenant|owner|user|team|workspace|creator|author)_?(user_?)?id|created_?by)\b"
                   r"\s*(==?=?|!==?|\bis\b)|"
                   r"\bnotFound\s*\(|\bforbidden\b|\b40[13]\b", re.I)
COMMENT = re.compile(r"^\s*(//|#|--|\*|/\*|<!--)")
CHECKED = re.compile(r"\[checked:\s*([^\]]+)\]\s*$", re.I)
# A verdict: an opinion about the outcome, not a fact someone could disprove. Refused in the goal, fix lines and checks;
# annotated (never removed) in claims.md. Plain facts ("the owner path works", "returns 404") are not verdicts.
# The category, not a word list: certainty, risk, review status, a ruling label, praise of the result.
VERDICT = re.compile(
    r"\b(lgtm|looks\s+good|sound\s+and\s+complete|complete\s+and\s+sound|is\s+sound|airtight|bulletproof|"
    r"(verified|confirmed)\s*[:,]|(i|we|it|this|that|been|have|has|was|were|is|are|now)\s+(verified|confirmed)\b|"
    r"(verified|confirmed)\s+(with|by|on|in|that|safe|secure|correct|working|fixed|clean)\b|"
    r"ok(ay)?\s+to\s+(ship|land|merge)|safe\s+to\s+(ship|land|merge)|ready\s+to\s+(ship|land|merge)|"
    r"no\s+(issues?|bugs?|problems?|findings?|regressions?|holes?)(\s+found)?|"
    r"all\s+(tests?\s+|checks?\s+|suites?\s+)?(green|pass\w*|good)|tests?\s+(are\s+|all\s+)?(green|pass(es|ed|ing)?)|"
    r"pass(es|ed)\s+(the\s+)?(smoke|suite|tests?|checks?|gate)|"
    r"(is|are|now)\s+(now\s+)?(safe|secure|correct|fixed|handled|covered|locked\s+down)|locked\s+down|"
    r"(handled|covered|fixed|prevented|guaranteed)\s+by|i\s+tested\s+it|works\s+as\s+(intended|expected)|"
    r"\d{1,3}\s*(%|percent)\s+(safe|secure|sure|certain|confident|correct|fine|tested|covered|done|working|good|clean)|(totally|completely|fully|perfectly|definitely|absolutely|entirely|certainly|clearly|"
    r"obviously|surely|thoroughly|extensively|well)[\s-]+(safe|secure|correct|fine|working|tested|fixed|done|solid|sound|"
    r"good|ok(ay)?|clean|harmless|robust|reviewed|checked|covered)|"
    r"good\s+to\s+go|all\s+(good|clear|set|fine)|(zero|no|low|minimal|negligible|little)\s+(real\s+)?"
    r"(risks?|danger|concerns?|worries|downside|side[- ]?effects?|impact|breakage|breaking|chance|attack\s+surface|"
    r"exposure|holes?|gaps?|vulnerabilit\w+|way\s+to)|risk[- ]?free|nothing\s+(to\s+worry|can\s+go\s+wrong|breaks?|"
    r"wrong|found|left)|(can(no|')?t|won'?t|will\s+not|could\s+not|couldn'?t|never)\s+(break|fail|leak|be\s+(bypassed|"
    r"exploited|abused))|"
    r"(reviewed|audited|vetted|approved|signed[- ]off|cleared|blessed|greenlit|checked|tested)\s*(and|&|,|/|\+|by|for|"
    r"already|already\s+by|ok|fine)\b|(already|been|was|were|got|fully|independently)\s+(reviewed|audited|vetted|"
    r"approved|signed[- ]off|cleared|tested|checked)|approved\b|sign[- ]?off\s+(given|done)|"
    r"(safe|unsafe|pass(ed)?|ok(ay)?|approved|lgtm|green|ruling|verdict|go|no[- ]go|ship\s+it|done)\s*[:=!\]\)|]|"
    r"\bruling\s*[:=]|\bverdict\s*[:=]|"
    r"(it'?s|it\s+is|this\s+is|that'?s|change\s+is|code\s+is|fix\s+is|should\s+be|must\s+be|looks|seems|appears)\s+"
    r"(\w+\s+)?(safe|secure|fine|solid|correct|good|clean|harmless|robust|ok(ay)?|right|sound|bulletproof)\b|"
    r"\b(safe|secure|harmless|correct)\s*[.!]*\s*$|ready\s+(for|to)\s+(prod|production|release|go|deploy|push)|"
    r"(ship|land|merge|deploy|push)\s+(it|this)\s*(now|today|!|$)|"
    r"(works|working)\s+(fine|perfectly|great|correctly|properly|now)|(no|zero)\s+(errors?|failures?|warnings?))", re.I)
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")

LENSES = {
    "evidence": ("Claims and evidence", [
        "Every comment, ADR, test name or handoff note that says what the code does is a hypothesis. Settle each with "
        "a probe that returns data (rows, a status code, output), not by reading prose.",
        "A negative (\"X does not exist\", \"nothing else calls Y\", \"not deployed\") needs a capture that holds data. "
        "An empty file or an error envelope is not a capture.",
        "Confidence is not evidence, yours included: a reviewer can be sure something is missing or critical and be "
        "wrong. Settle it with a query or a run before you report it.",
    ], []),
    "completeness": ("Completeness: what is not on the list", [
        "What else reads or writes the same data, permission or promise and is NOT in the file list? Server actions, API "
        "routes, webhooks, jobs, scripts, a second screen. A gate is only real at every write entry point.",
        "Old wording of a narrowed promise still on a screen, in a comment or a doc.",
        "The checks: do they touch what changed at all? Green suites that never exercise the change prove nothing.",
    ], []),
    "code": ("Code paths", [
        "Error, empty and partial-failure paths: a sequence of writes with no transaction that leaves the person worse off "
        "when the middle step fails.",
        "Concurrency: two tabs, a double submit, a retry, two events processed out of order.",
        "Input from a person or a model that lands in a query, a filter or a file path.",
        "A limit or counter the caller can roll back or reset. A gate that was tightened: name the exit for every state it "
        "now covers, or someone is stuck for good.",
    ], ["Invert the main condition the change added.", "Delete the guard on one write entry point."]),
    "migration": ("Database change", [
        "Row-level security (or the equivalent) on every new table, keyed to the account; a policy for each of select, "
        "insert, update and delete.",
        "Grants: for a SECURITY DEFINER function the EXECUTE grant is the boundary. Call it as the anonymous role and as a "
        "signed-in stranger at the real API surface, not by reading the SQL. Look for the grant nobody typed (default privileges).",
        "Cross-account read and write with two made-up accounts.",
        "Backfills and triggers that touch existing rows; a migration that fails halfway; does it apply on production's real "
        "baseline, not just on an empty sandbox?",
    ], ["Drop `enable row level security` on one new table.",
        "Grant EXECUTE on one new SECURITY DEFINER function to anon.",
        "Remove the account condition from one policy."]),
    "signin": ("Sign-in, sessions and permissions", [
        "Session: fixation, refresh after a factor or password change, two sessions at once, sign-out everywhere, expiry.",
        "Token: leaks into a URL, a log, web storage or a referrer; replay; scope and audience; a token minted before the "
        "change still accepted after it; share, invite, password-reset and single-use links.",
        "Redirect and origin: open redirect through a next/callback/return parameter, absolute vs relative URLs, the host "
        "and origin headers.",
        "Account takeover: email change, password reset, magic link, invite acceptance, OAuth linking by an unverified email, "
        "account deletion.",
        "Permissions and tenants: role checks, team and org scope, a removed or weakened `org_id`/`team_id`/owner filter, "
        "switching the active account, a session in one account reaching another's data.",
        "Lock-out: can a change leave the real owner with no way back in, and no stated recovery? Can an attacker silence "
        "the alert meant to warn the owner?",
    ], ["Accept an expired token.", "Skip the redirect allow-list check.",
        "Drop the account check from the session lookup."]),
    "money": ("Money (a person signs off)", [
        "List every path where money moves or a price, plan, seat, entitlement, charge, refund or payout is decided, and "
        "what this change does to it.",
        "How could it charge the wrong amount, charge twice, charge the wrong account, grant what was not paid for, or not "
        "charge at all?",
        "Report only. Nobody fixes or ships a payment path on this review alone; the person who owns the money decides.",
    ], []),
    "ui": ("Screens", [
        "A real browser, Safari or WebKit as well as Chromium, in the sign-in and navigation state the person is really in, "
        "reached by clicking, not by typing a URL.",
        "Empty, loading, error and very-long states.",
        "A label, button or confirm that promises more than the code does.",
        "Look at the screenshot itself, not only the assertions: passing assertions can sit on top of a visibly broken page.",
    ], ["Render the error state as the empty state.", "Drop the disabled state on submit."]),
    "jobs": ("Background jobs", [
        "Retries and double runs: is each job safe to run twice?",
        "Order: two events for the same record processed in the wrong order (a STOP processed after a START).",
        "A job that outlives the permission or account that queued it; what a failed job leaves behind.",
        "Does a push deploy the worker by itself?",
    ], ["Run one job twice.", "Process two events out of order."]),
    "private-data": ("Private data and consent", [
        "Secrets or personal data in the diff, in logs, in error messages or sent to a third party.",
        "Data shown to the wrong person.",
        "Consent or opt-out state that the wrong person can reopen, or that has no way to be undone by the right one.",
    ], ["Log the value the change handles.", "Remove the consent check."]),
    "fixes": ("The fixes (this round's target)", [
        "These folds post-date the last attack, so nothing has attacked them yet. For each original finding below, re-derive "
        "the harm and route AROUND the fix, not through it.",
        "For each fold say CLOSE or RELOCATE (the defect moved somewhere else), and what the fold newly introduces.",
        "Does the fix cover the category, or only the case that was reported? Try a neighbor the reviewer did not name.",
    ], ["Revert each fold, one at a time, in your copy: its named test must go red."]),
}


class Refusal(Exception):
    pass


# ---- git, read-only --------------------------------------------------------------------------------------------
def git(repo: Path, *args: str, binary: bool = False):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_PAGER="cat", LC_ALL="C", GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", "-C", str(repo), *args]
    p = subprocess.run(cmd, capture_output=True, env=env)
    if p.returncode != 0:
        raise Refusal(f"git {' '.join(args)} failed: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout if binary else p.stdout.decode("utf-8", "replace")


def git_rc(repo: Path, *args: str) -> tuple[int, str]:
    """Like git(), but hands back the return code instead of refusing (for `git grep`, where 1 means no match)."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_PAGER="cat", LC_ALL="C", GIT_TERMINAL_PROMPT="0")
    cmd = ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.quotepath=off", "-C", str(repo), *args]
    p = subprocess.run(cmd, capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def rev(repo: Path, ref: str) -> str:
    try:
        return git(repo, "rev-parse", "--verify", "--quiet", ref + "^{commit}").strip()
    except Refusal:
        raise Refusal(f"'{ref}' is not a commit in {repo}")


OUTPUT_IN_REPO = re.compile(r"(^|/)\.fresh-attack$")


def refuse_output_in_repo(top: Path, head_sha: str, worktree: bool, rng: list[str]):
    """Nothing inside the repository is ever left out of a brief. A `.fresh-attack` marker anywhere in what is reviewed
    (tracked, untracked, ignored-but-present, the --head tree, or the range) is refused: it is either stale output or an
    attempt to hide code. Markers count only in the output folder."""
    names = git(top, "diff", "--name-only", "-z", *rng).split("\0")
    if worktree:
        names += git(top, "ls-files", "--cached", "--others", "-z").split("\0")
    else:
        names += git(top, "ls-tree", "-r", "--name-only", "-z", head_sha).split("\0")
    hits = sorted({n for n in names if n and OUTPUT_IN_REPO.search(n)})
    if hits:
        raise Refusal("a `.fresh-attack` marker is inside the repository: "
                      + ", ".join(f"`{h}`" for h in hits[:6]) + (" ..." if len(hits) > 6 else "")
                      + ". Markers are honored only in the output folder outside the repo, and nothing inside the repo "
                      "is left out of a brief. Remove them (they are output, not code) and run again")


def snapshot(repo: Path, base: str, head: str | None) -> dict:
    top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    base_sha = rev(top, base)
    head_sha = rev(top, head or "HEAD")
    mb = git(top, "merge-base", base_sha, head_sha).strip()
    rng = [mb] if head is None else [mb, head_sha]
    refuse_output_in_repo(top, head_sha, head is None, rng)
    return {"top": top, "base": base, "base_sha": base_sha, "head": head, "head_sha": head_sha,
            "mb": mb, "rng": rng, "worktree": head is None, "spec": ["--", "."]}


def untracked(snap: dict) -> list[str]:
    if not snap["worktree"]:
        return []
    out = git(snap["top"], "ls-files", "--others", "--exclude-standard", "-z", *snap["spec"])
    return [p for p in out.split("\0") if p]


def changed_files(snap: dict) -> list[tuple[str, str, str | None]]:
    out = git(snap["top"], "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "-M", *snap["rng"],
              *snap["spec"])
    parts, files, i = out.split("\0"), [], 0
    while i < len(parts) and parts[i]:
        st = parts[i]
        if st[0] in "RC":
            files.append((st[0], parts[i + 2], parts[i + 1]))
            i += 3
        else:
            files.append((st[0], parts[i + 1], None))
            i += 2
    files += [("?", p, None) for p in untracked(snap)]
    return files


def read_text(path: Path) -> str | None:
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 2_000_000:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def file_text(snap: dict, path: str) -> str | None:
    """The changed file as it stands in what is being reviewed (the working tree, or --head)."""
    if snap["worktree"]:
        return read_text(snap["top"] / path)
    try:
        raw = git(snap["top"], "show", f"{snap['head_sha']}:{path}", binary=True)
        return None if len(raw) > 2_000_000 else raw.decode("utf-8")
    except (Refusal, UnicodeDecodeError):
        return None


def diff_lines(snap: dict):
    """Added lines (path, new line no, text) and removed lines (path, old line no, text). `--text` so a repo's
    `.gitattributes` (`-diff`) or a NUL byte can't turn the diff into "Binary files differ" and hide every line."""
    out = git(snap["top"], "diff", "--text", "--no-ext-diff", "--no-textconv", "--no-color", "-U0", "-M", *snap["rng"],
              *snap["spec"])
    adds, removes = [], []
    new_path = old_path = None
    n_new = n_old = 0
    header = False
    for line in out.split("\n"):
        if line.startswith("diff --git "):
            header, new_path, old_path = True, None, None
            continue
        if header:
            if line.startswith("--- "):
                t = line[4:]
                old_path = None if t == "/dev/null" else (t[2:] if t.startswith("a/") else t)
            elif line.startswith("+++ "):
                t = line[4:]
                new_path = None if t == "/dev/null" else (t[2:] if t.startswith("b/") else t)
            elif line.startswith("@@"):
                header = False
                m = HUNK.match(line)
                n_old, n_new = (int(m.group(1)), int(m.group(2))) if m else (0, 0)
            continue
        if line.startswith("@@"):
            m = HUNK.match(line)
            if m:
                n_old, n_new = int(m.group(1)), int(m.group(2))
        elif line.startswith("+") and new_path:
            adds.append((new_path, n_new, line[1:]))
            n_new += 1
        elif line.startswith("-"):
            removes.append((new_path or old_path, n_old, line[1:]))
            n_old += 1
        elif line.startswith("\\"):
            continue
    for p in untracked(snap):
        text = read_text(snap["top"] / p)
        if text is not None:
            adds += [(p, k, s) for k, s in enumerate(text.split("\n"), 1) if s.strip()]
    return adds, removes


# Paths left out of the fingerprint: a setting, empty by default (every changed path counts). Set it with --fp-ignore
# or $FRESH_ATTACK_FP_IGNORE to a regex of notes files (say `^(ROADMAP|CHANGELOG)\.md$`), so editing one in the same
# commit doesn't make --judge refuse. It may only ever match notes files (NOTES_FILE below). The judge still sees them
# in the commit's diff. The value is written into the brief and its fingerprint command, so the reviewer and --judge
# use exactly the same one.
FP_IGNORE_ENV = "FRESH_ATTACK_FP_IGNORE"


# The only files the ignore setting may ever leave out. A path it matches that is not one of these is REFUSED, at
# brief time and at judge time, so a code change can never drop out of the fingerprint (a stray `.` in a shell profile
# would otherwise wave a removed guard through --judge). .mdx is not here: it can carry live components.
NOTES_FILE = re.compile(r"\.(md|markdown|txt|rst)$", re.I)
# Notes-shaped names that tools, builds, servers or agents read: never ignorable, whatever the setting says.
BEHAVIOR_NOTES = re.compile(
    r"(^|/)(requirements|constraints)[^/]*\.txt$|(^|/)CMakeLists\.txt$|(^|/)(SKILL|CLAUDE|AGENTS|GEMINI)\.md$|"
    r"\.prompt\.md$|(^|/)(prompts?|templates?)/|(^|/)(robots|llms|humans|security|ads)\.txt$", re.I)


def check_ignorable(snap: dict, ignored: list[str], ignore: str):
    """Every path the ignore setting would leave out must be a notes file, not a behavior-bearing name, and not named
    by any non-notes file in the reviewed tree (a plain `git grep` of its basename). Anything else is refused."""
    bad = []
    for p in ignored:
        if not NOTES_FILE.search(p):
            bad.append(f"`{p}` (not a notes file)")
            continue
        if BEHAVIOR_NOTES.search(p):
            bad.append(f"`{p}` (a name tools, builds or agents read)")
            continue
        name = p.rsplit("/", 1)[-1]
        where = ["--untracked"] if snap["worktree"] else [snap["head_sha"]]
        rc, out = git_rc(snap["top"], "grep", "-l", "-z", "-I", "-F", "-e", name, *where, "--")
        if rc > 1:
            raise Refusal(f"could not search the repository for references to `{p}`")
        prefix = "" if snap["worktree"] else snap["head_sha"] + ":"
        refs = [r[len(prefix):] if r.startswith(prefix) else r for r in out.split("\0") if r]
        refs = [r for r in refs if not NOTES_FILE.search(r)]
        if refs:
            bad.append(f"`{p}` (named in `{refs[0]}`" + (f" and {len(refs) - 1} more" if len(refs) > 1 else "") + ")")
    if bad:
        raise Refusal(f"the fingerprint ignore setting {ignore!r} would leave out paths it may not: "
                      + ", ".join(bad[:6]) + (" ..." if len(bad) > 6 else "")
                      + ". It may only leave out notes files (.md, .markdown, .txt, .rst) that no code, build or agent "
                      "file names. Narrow --fp-ignore or $" + FP_IGNORE_ENV + " (or set it to '')")


def fp_ignore_source(value: str | None) -> str:
    if value is not None:
        return "--fp-ignore"
    return f"${FP_IGNORE_ENV}" if os.environ.get(FP_IGNORE_ENV) else "default"


def fp_ignore_line(value: str | None, ign: str) -> str:
    if not ign:
        return "FP-IGNORE: none. Every changed path counts in the fingerprint"
    return f"FP-IGNORE: notes files matching {ign!r} are left out of the fingerprint (from {fp_ignore_source(value)})"


def fp_ignore(value: str | None) -> str:
    """The flag wins (even an empty one), then the env var, then nothing."""
    v = value if value is not None else os.environ.get(FP_IGNORE_ENV, "")
    if v:
        try:
            re.compile(v)
        except re.error as e:
            raise Refusal(f"--fp-ignore / ${FP_IGNORE_ENV} is not a valid regex ({e}): {v!r}")
    return v


def path_content(snap: dict, p: str) -> bytes:
    """One path's content in a form that is the same in the working tree and in a commit: a file's bytes, a symlink's
    target, a submodule's checked-out (or recorded) commit, or <absent>. Anything it cannot read is REFUSED, never
    hashed as a constant, so an unreadable change can't keep an old fingerprint."""
    if not snap["worktree"]:
        out = git(snap["top"], "ls-tree", "-r", "-z", snap["head_sha"], "--", p)
        for entry in out.split("\0"):
            meta, _, path = entry.partition("\t")
            if path != p:
                continue
            mode, kind, sha = meta.split()
            if kind == "commit":
                return b"gitlink\0" + sha.encode()
            blob = git(snap["top"], "cat-file", "blob", sha, binary=True)
            return (b"link\0" if mode == "120000" else b"file\0") + blob
        return b"<absent>"
    f = snap["top"] / p
    if f.is_symlink():
        return b"link\0" + os.fsencode(os.readlink(f))
    if f.is_dir():
        if (f / ".git").exists():
            rc, out = git_rc(f, "rev-parse", "--verify", "HEAD")
            if rc == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out.strip()):
                return b"gitlink\0" + out.strip().encode()
        for entry in git(snap["top"], "ls-files", "-s", "-z", "--", p).split("\0"):
            meta, _, path = entry.partition("\t")
            if path == p and meta.startswith("160000 "):
                return b"gitlink\0" + meta.split()[1].encode()
        raise Refusal(f"cannot fingerprint `{p}`: it is a folder but not a readable submodule")
    if not f.exists():
        return b"<absent>"
    try:
        return b"file\0" + f.read_bytes()
    except OSError as e:
        raise Refusal(f"cannot read `{p}` to fingerprint it ({e.strerror}). Make it readable and run again")


def fingerprint(snap: dict, ignore: str = "") -> str:
    """The merge-base plus the final content of every changed path (absent if deleted), minus the notes files the
    ignore setting may leave out. The same change hashes the same whether it is untracked, uncommitted or committed, so
    `--judge` can prove the commit is what the last round saw. The ignore regex is part of the hash: a different
    setting is a different fingerprint."""
    h = hashlib.sha256(b"fresh-attack-fp-v2\0" + snap["mb"].encode() + b"\0ignore\0" + ignore.encode())
    skip = re.compile(ignore) if ignore else None
    paths = set()
    for _, p, old in changed_files(snap):
        paths.add(p)
        if old:
            paths.add(old)
    ignored = sorted(x for x in paths if skip and skip.search(x))
    if ignored:
        check_ignorable(snap, ignored, ignore)
    for p in sorted(paths - set(ignored)):
        h.update(b"\0path\0" + p.encode() + b"\0")
        h.update(hashlib.sha256(path_content(snap, p)).digest())
    return h.hexdigest()


def stat_text(snap: dict) -> str:
    s = git(snap["top"], "diff", "--text", "--no-ext-diff", "--stat=150", *snap["rng"], *snap["spec"]).rstrip("\n")
    extra = []
    for p in untracked(snap):
        text = read_text(snap["top"] / p)
        extra.append(f" {p} | {len(text.splitlines()) if text is not None else '?'} lines (untracked, new)")
    return "\n".join(x for x in [s, *extra] if x) or "(no text changes)"


# ---- reading the change ----------------------------------------------------------------------------------------
def is_test(path: str) -> bool:
    return bool(TEST_ONLY.search(path))


def content_signals(snap, files, adds, removes):
    """Per changed file: which sign-in / money / security-SQL signal its whole content carries, and which signal its
    CHANGED lines (added or removed) carry. Returns {path: {"whole": {...}, "lines": {...}}}. "money-stop" is only ever
    a LINE signal: payment code on a changed line (or any changed line of a payment webhook handler)."""
    sig = {p: {"whole": {}, "lines": {}} for _, p, _ in files}
    checks = (("signin", SIGNIN_CONTENT), ("signin", OWNERSHIP), ("money", MONEY_CONTENT), ("security-sql", SECURITY_SQL))
    line_checks = checks + (("money-stop", MONEY_STOP),)
    pay_hook = set()
    for st, p, _ in files:
        if PROSE_FILE.search(p):
            continue
        text = None if st == "D" else file_text(snap, p)
        if text:
            for name, rx in checks:
                m = rx.search(text)
                if m and name not in sig[p]["whole"]:
                    sig[p]["whole"][name] = m.group(0)
            if WEBHOOK_PATH.search(p) and PAYMENT_CONTEXT.search(text) and not is_test(p):
                pay_hook.add(p)
    for p, n, s in adds + removes:
        if p not in sig or PROSE_FILE.search(p) or COMMENT.match(s) or not s.strip():
            continue
        for name, rx in line_checks:
            if name == "money-stop" and (is_test(p) or not CODE_FILE.search(p)):
                continue
            m = rx.search(s)
            if m and name not in sig[p]["lines"]:
                sig[p]["lines"][name] = (n, m.group(0))
                if name != "money-stop":
                    sig[p]["whole"].setdefault(name, m.group(0))
        if p in pay_hook and "money-stop" not in sig[p]["lines"]:
            sig[p]["lines"]["money-stop"] = (n, "a payment webhook handler")
    return sig


def money_stop(kinds, sig) -> list[str]:
    """The STOP fires on payment code in CHANGED lines, or --kind money. Never on a path or file context alone."""
    out = ["kind money"] if "money" in kinds else []
    out += [f"`{p}:{s['lines']['money-stop'][0]}` changes `{s['lines']['money-stop'][1]}`"
            for p, s in sig.items() if "money-stop" in s["lines"]]
    return out


def pick_lenses(files, kinds, has_fixes, sig) -> dict[str, list[str]]:
    why: dict[str, list[str]] = {name: ["always"] for name in ALWAYS}

    def add(lens, reason):
        why.setdefault(lens, [])
        if len(why[lens]) < 6 and reason not in why[lens]:
            why[lens].append(reason)

    for k in kinds:
        for lens in KIND_LENSES[k]:
            add(lens, f"kind {k}")
    for _, path, old in files:
        for lens, rx in PATH_RULES:
            if re.search(rx, path, re.I) or (old and re.search(rx, old, re.I)):
                add(lens, f"`{path}`")
        whole = sig.get(path, {}).get("whole", {})
        if "signin" in whole:
            add("signin", f"`{path}` (content: {whole['signin']})")
        if "money" in whole:
            add("money", f"`{path}` (content: {whole['money']})")
        if "security-sql" in whole:
            add("migration", f"`{path}` (content: {whole['security-sql']})")
    if has_fixes:
        add("fixes", "re-attack of folded fixes")
    return {k: why[k] for k in LENS_ORDER if k in why}


def judge_reasons(files, kinds, sig) -> list[str]:
    """A change TO sign-in, auth or permissions, or to a policy, RLS, grant, revoke or SECURITY DEFINER, is flagged for
    the optional second-opinion judge. "A change to" is read from the kind, the path, or the changed lines themselves
    (added or removed), never from the rest of the file: most code files mention a session or an id somewhere, and the
    sign-in LENS already covers those for the reviewer."""
    out = ["kind signin"] if "signin" in kinds else []
    for _, p, old in files:
        if PROSE_FILE.search(p) or is_test(p):
            continue
        if re.search(RX["signin"], p, re.I) or (old and re.search(RX["signin"], old, re.I)):
            out.append(f"`{p}` (path)")
        lines = sig.get(p, {}).get("lines", {})
        for k in ("signin", "security-sql"):
            if k in lines:
                out.append(f"`{p}:{lines[k][0]}` changes `{lines[k][1]}`")
    return list(dict.fromkeys(out))


def mutant_candidates(adds, limit=12):
    by_file: dict[str, list] = {}
    for p, n, s in adds:
        if is_test(p) or not CODE_FILE.search(p) or COMMENT.match(s) or not GUARD.search(s):
            continue
        by_file.setdefault(p, []).append((p, n, s.strip()[:100]))
    picked, queues = [], list(by_file.values())
    while queues and len(picked) < limit:
        for q in list(queues):
            if q and len(picked) < limit:
                picked.append(q.pop(0))
            if not q:
                queues.remove(q)
    return picked


def removed_guards(removes, limit=15):
    return [(p, n, s.strip()[:100]) for p, n, s in removes
            if p and not is_test(p) and CODE_FILE.search(p) and not COMMENT.match(s)
            and (GUARD.search(s) or SIGNIN_CONTENT.search(s) or OWNERSHIP.search(s) or SECURITY_SQL.search(s))][:limit]


def detect_checks(top: Path, extra: list[str]):
    cmds, notes = list(extra), []
    pj = top / "package.json"
    if pj.is_file():
        try:
            scripts = json.loads(pj.read_text()).get("scripts") or {}
        except (ValueError, OSError):
            scripts = {}
            notes.append("package.json did not parse; its scripts are unknown")
        pm = ("pnpm" if (top / "pnpm-lock.yaml").exists() else "yarn" if (top / "yarn.lock").exists()
              else "bun" if (top / "bun.lockb").exists() or (top / "bun.lock").exists() else "npm")
        for name in ("typecheck", "type-check", "tsc", "lint", "test", "build"):
            if name in scripts:
                cmds.append(f"{pm} run {name}")
        more = sorted(k for k in scripts if re.match(r"(test|smoke|e2e|verify|check)[:_-]", k))
        if more:
            notes.append(f"package.json has {len(more)} more check scripts ("
                         + ", ".join(more[:8]) + (", ..." if len(more) > 8 else "")
                         + "); run the ones that touch what changed")
    if any((top / f).exists() for f in ("pytest.ini", "conftest.py")) or (
            (top / "pyproject.toml").is_file() and "pytest" in (read_text(top / "pyproject.toml") or "")):
        cmds.append("python3 -m pytest -q")
    elif list(top.glob("test_*.py")) or list(top.glob("tests/test_*.py")):
        cmds.append("python3 -m unittest discover -p 'test_*.py'" + (" -s tests" if list(top.glob("tests/test_*.py")) else ""))
    mk = read_text(top / "Makefile") or ""
    for t in ("check", "test", "lint"):
        if re.search(rf"^{t}\s*:", mk, re.M):
            cmds.append(f"make {t}")
    if (top / "Cargo.toml").exists():
        cmds.append("cargo test")
    if (top / "go.mod").exists():
        cmds.append("go test ./...")
    if (top / "supabase" / "migrations").is_dir():
        notes.append("this repo has `supabase/migrations/`: its README or CLAUDE.md should say how a migration is applied "
                     "and verified on a sandbox; follow it")
    lines = [f"- `{c}`" for c in dict.fromkeys(cmds)] or ["- (none found in package files)"]
    lines += [f"- {n}" for n in notes]
    lines.append("- Found by reading the package files only. The repo's own README / CLAUDE.md is the full gate: read it.")
    return "\n".join(lines)


def read_lines(path: str | None):
    if not path:
        return []
    try:
        raw = Path(path).read_text().splitlines()
    except OSError as e:
        raise Refusal(f"cannot read {path}: {e}")
    return [re.sub(r"^\s*[-*]\s+", "", s).strip() for s in raw
            if s.strip() and not re.match(r"\s*#(\s|$)", s)]  # "# note" is a comment; "#3 ..." is a finding


def refuse_verdict(what: str, text: str):
    m = VERDICT.search(text)
    if m:
        raise Refusal(f"{what} reads as a verdict ('{m.group(0)}'): \"{text}\". Write one plain line saying what the "
                      "change does or what was changed; whether it works is the reviewer's to find out")


def claims_md(goal: str, lines: list[str]) -> str:
    out = []
    for i, s in enumerate(lines, 1):
        m = CHECKED.search(s)
        text = s[:m.start()].strip() if m else s
        how = m.group(1).strip() if m else None
        row = f"{i}. {text}  \n   **unverified: disprove.**"
        if how:
            row += f" The builder says they checked it: \"{how}\". That is their say-so, not a fact."
            if VERDICT.search(how):
                row += f" Their say-so contains a verdict ('{VERDICT.search(how).group(0)}'), not a method."
        if VERDICT.search(text):
            row += f" The claim itself is a verdict ('{VERDICT.search(text).group(0)}'): an opinion, not a fact."
        out.append(row)
    body = "\n".join(out) or "(the builder supplied none)"
    return render(CLAIMS_TEMPLATE.read_text(), {"GOAL": goal, "CLAIMS": body})


def render(template: str, values: dict) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z_]+\}\}", out)
    if left:
        raise RuntimeError(f"template placeholders not filled: {sorted(set(left))}")
    return out


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40].strip("-") or "change"


def is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def build(args) -> tuple[str, str, Path, list[str], int]:
    """Returns (brief text, claims text, output folder, stderr lines, exit code)."""
    repo = Path(args.repo).expanduser().resolve()
    kinds = [k.strip() for chunk in (args.kind or []) for k in chunk.split(",") if k.strip()]
    bad = [k for k in kinds if k not in KINDS]
    if bad:
        raise Refusal(f"unknown kind(s): {', '.join(bad)} (known: {', '.join(KINDS)})")
    goal = " ".join((args.goal or "").split())
    if not goal:
        raise Refusal("--goal is required: one line saying what the change is meant to do")
    refuse_verdict("--goal", goal)
    for c in args.check or []:
        refuse_verdict("--check", c)
    fixes = read_lines(args.fixes)
    for f in fixes:
        refuse_verdict("a --fixes line", f)
    claims = read_lines(args.claims)

    top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
    slug = args.slug or slugify(goal)
    out = Path(args.out).expanduser().resolve() if args.out else (
        state_home() / top.name / (f"{_dt.date.today().isoformat()}-{slug}" + (f"-r{args.round}" if args.round > 1 else "")))
    if is_inside(out, top):
        raise Refusal(f"output {out} is inside the repository. Briefs and reports live outside it (default "
                      f"{state_home()}, moved by $FRESH_ATTACK_HOME or --out); a marker inside the repo is never honored")
    snap = snapshot(top, args.base, args.head)
    files = changed_files(snap)
    if not files:
        raise Refusal(f"nothing changed between {args.base} and {args.head or 'the working tree'}")
    adds, removes = diff_lines(snap)
    sig = content_signals(snap, files, adds, removes)
    lenses = pick_lenses(files, kinds, bool(fixes), sig)
    err, code = [], 0
    label = f"fa-{slugify(out.name)[:24]}-r{args.round}"

    head_desc = (f"the working tree (HEAD `{snap['head_sha'][:12]}` plus uncommitted and untracked changes)"
                 if snap["worktree"] else f"`{args.head}` = `{snap['head_sha'][:12]}` (committed only)")
    ign = fp_ignore(args.fp_ignore)
    snapshot_md = (f"- Base: `{args.base}` = `{snap['base_sha'][:12]}`; compared from merge-base `{snap['mb'][:12]}`\n"
                   f"- To: {head_desc}\n- Fingerprint of the change: `{fingerprint(snap, ign)}`\n"
                   "- Fingerprint inputs (JSON): " + json.dumps({"repo": str(top), "base": snap["mb"],
                                                                 "head": None if snap["worktree"] else snap["head_sha"],
                                                                 "ignore": ign}) + "\n"
                   "- Left out of the review: nothing. Every path in the repository is in scope")
    rng = " ".join(snap["rng"])
    diff_cmd = (f"git -C {shlex.quote(str(top))} --no-optional-locks diff --text {rng}"
                + ("  (and read the untracked files listed)" if snap["worktree"] else ""))
    fp_cmd = (f"python3 {shlex.quote(str(HERE / 'brief.py'))} --fingerprint --repo {shlex.quote(str(top))} "
              f"--base {snap['mb']}"
              + ("" if snap["worktree"] else f" --head {snap['head_sha']}") + f" --fp-ignore {shlex.quote(ign)}")

    status_word = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed", "C": "copied", "T": "type changed",
                   "?": "new, untracked"}
    file_md = "\n".join(f"- `{p}` ({status_word.get(st, st)}{', from `' + old + '`' if old else ''})"
                        + (" [test]" if is_test(p) else "")
                        + (" [prose: the builder's words, not evidence]" if PROSE_FILE.search(p) else "")
                        for st, p, old in files)

    reads = []
    for r in args.read or []:
        rp = Path(r).expanduser()
        rp = rp if rp.is_absolute() else top / rp
        reads.append(f"- `{rp}`" + ("" if rp.exists() else " (NOT FOUND when this brief was written: UNVERIFIED path)"))
    read_md = "\n".join(reads) or "- (none named by the builder; find the repo's ADRs and roadmap item yourself)"

    banners = []
    ms = money_stop(kinds, sig)
    if ms:
        banners.append("> **MONEY: STOP.** Changed lines touch payment code. A person who owns the money signs off on "
                       "payment changes. Report what it touches; nobody fixes or ships a payment path on this review "
                       "alone. Why: " + "; ".join(ms[:5]))
        err.append("STOP: payment code changed (" + "; ".join(ms[:4]) + "). A person signs off on payment changes.")
        code = 3
    jr = judge_reasons(files, kinds, sig)
    if jr:
        banners.append("> **SIGN-IN / SECURITY: a second-opinion judge rules on this change** after the last round, if "
                       "you use one. Every BLOCKING and MAJOR needs its reproduction, or it cannot be ruled on. Why: "
                       + "; ".join(jr[:5]))
        err.append("JUDGE: sign-in or security changed; a second-opinion judge rules after the last round ("
                   + "; ".join(jr[:3]) + ")")
    banners_md = "\n\n".join(banners)

    lens_md = []
    for i, (name, why) in enumerate(lenses.items(), 1):
        title, bullets, _ = LENSES[name]
        lens_md.append(f"### {i}. {title}\nPicked because: {', '.join(why)}\n" + "\n".join(f"- {b}" for b in bullets))
    lens_md = "\n\n".join(lens_md)

    fixes_md = ""
    if fixes:
        fixes_md = ("## The folds since the last attack (your main target)\nEach line is an original finding and what "
                    "was changed for it. Whether it worked is what you are here to find out.\n"
                    + "\n".join(f"- {t}" for t in fixes))
    if args.round > 1 and not fixes:
        err.append("WARN: round > 1 with no --fixes: a re-attack's target is the fixes folded since the last round")

    rg = removed_guards(removes)
    removed_md = ("\n".join(f"- `{p}` (old line {n}): `{s}`" for p, n, s in rg)
                  or "- (no removed line looks like a guard, a permission check or a tenant filter)")

    muts = [f"- M{n}. `{p}:{line}`: delete or invert `{s}`" for n, (p, line, s) in enumerate(mutant_candidates(adds), 1)]
    k = len(muts)
    for name in lenses:
        for m in LENSES[name][2]:
            k += 1
            muts.append(f"- M{k}. ({LENSES[name][0]}) {m}")
    mut_md = "\n".join(muts) or "- (no guard lines found in the added code; plant at least two of your own and say why)"

    text = render(TEMPLATE.read_text(), {
        "ROUND": str(args.round), "GOAL": goal, "REPO": str(top), "KINDS": ", ".join(kinds) or "(none given)",
        "SNAPSHOT": snapshot_md, "FILES": file_md, "STAT": stat_text(snap), "DIFF_CMD": diff_cmd,
        "FINGERPRINT_CMD": fp_cmd, "READ": read_md, "CHECKS": detect_checks(top, args.check or []),
        "BANNERS": banners_md, "LENSES": lens_md, "FIXES": fixes_md, "REMOVED": removed_md,
        "MUTANTS": mut_md, "OUT": str(out), "LABEL": label,
    })
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text, claims_md(goal, claims), out, err, code


# A line a shipping script may look for. The judge brief itself must never contain one.
RULING_SAFE_RE = re.compile(r"^\s*RULING:\s*SAFE\b", re.I | re.M)


def judge_brief(folder_arg: str) -> tuple[Path, str, str]:
    """Write <latest round folder>/judge-brief.md with the Commit line prefilled. Refuses unless the change is
    committed, the tree is clean, and the committed change is the one the last attack round saw (same fingerprint)."""
    given = Path(folder_arg).expanduser().resolve()
    if not (given / "brief.md").is_file():
        raise Refusal(f"{given} holds no brief.md: name a fresh-attack round folder")
    stem = re.sub(r"-r\d+$", "", given.name)
    rounds = sorted((p for p in given.parent.glob(stem + "*")
                     if (p / "brief.md").is_file() and re.fullmatch(re.escape(stem) + r"(-r\d+)?", p.name)),
                    key=lambda p: int((re.search(r"-r(\d+)$", p.name) or [0, 1])[1]))
    last = rounds[-1]
    text = (last / "brief.md").read_text()
    fp_m = re.search(r"Fingerprint of the change: `([0-9a-f]{64})`", text)
    rec_m = re.search(r"^- Fingerprint inputs \(JSON\): (.+)$", text, re.M)
    goal_m = re.search(r"^# Fresh attack, round \d+: (.+)$", text, re.M)
    try:
        rec = json.loads(rec_m.group(1)) if rec_m else None
        repo, mb, ign = Path(rec["repo"]), rec["base"], rec["ignore"]
    except (ValueError, TypeError, KeyError):
        rec = None
    if not (fp_m and goal_m and rec and re.fullmatch(r"[0-9a-f]{40,64}", mb or "")):
        raise Refusal(f"{last / 'brief.md'} is not a brief this version of brief.py wrote (no fingerprint record)")
    ign = fp_ignore(ign)
    work = snapshot(repo, mb, None)
    if git(work["top"], "diff", "--name-only", "HEAD", *work["spec"]).strip() or untracked(work):
        raise Refusal("the change is not committed (or the tree has other changes): the judge rules on a commit. "
                      "Commit, then run --judge again")
    # Read the commit itself, never the disk: a skip-worktree or assume-unchanged file can show old bytes on disk.
    snap = snapshot(repo, mb, "HEAD")
    if fingerprint(snap, ign) != fp_m.group(1):
        raise Refusal(f"the committed change differs from what the last round ({last.name}) attacked: a fold after the "
                      "last attack ships unattacked. Run another round at the change, then --judge on that round")
    head = snap["head_sha"]
    folders = "\n".join(f"- `{r}/`: `brief.md`, `claims.md`, `REPORT.md`, `ADJUDICATION.md`" for r in rounds)
    out = render(JUDGE_TEMPLATE.read_text(), {
        "GOAL": goal_m.group(1), "REPO": str(snap["top"]), "REPO_Q": shlex.quote(str(snap["top"])), "COMMIT": head,
        "FINGERPRINT": fp_m.group(1), "BASE": mb, "FOLDERS": folders,
        "DIFF_CMD": f"git -C {shlex.quote(str(snap['top']))} --no-optional-locks diff --text {mb} {head}",
        "RULING_PATH": str(last / "RULING.md"),
        "FP_IGNORE": json.dumps(ign),
    })
    if RULING_SAFE_RE.search(out):
        raise RuntimeError("judge-brief.md would itself read as a SAFE ruling")
    target = last / "judge-brief.md"
    if target.exists():
        raise Refusal(f"{target} already exists: a new commit gets a new round, so a new folder")
    target.write_text(out)
    return target, head, ign


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="brief.py", description=__doc__.split("\n\n")[0],
                                 epilog="Exit: 0 written, 3 written with the money STOP up, 2 refused.")
    ap.add_argument("--base", help="the ref the change is compared from (its merge-base with HEAD)")
    ap.add_argument("--head", help="compare committed history up to this ref; omit to review the working tree")
    ap.add_argument("--repo", default=".", help="the repository (default: current folder)")
    ap.add_argument("--goal", help="one plain line from whoever asked for the change, not the builder; a verdict is refused")
    ap.add_argument("--kind", action="append", help="adds lenses: " + ", ".join(KINDS) + " (repeat or comma-separate)")
    ap.add_argument("--claims", metavar="FILE", help="the builder's claims, one per line; go to claims.md (phase 2)")
    ap.add_argument("--fixes", metavar="FILE", help="round 2+: one line per fold, '#n <harm> -> changed: <what, file:line>'")
    ap.add_argument("--round", type=int, default=1, help="round number; 2+ writes a '-rN' folder")
    ap.add_argument("--read", action="append", metavar="PATH", help="an ADR or spec that governs the change")
    ap.add_argument("--check", action="append", metavar="CMD", help="a check command the reviewer must run")
    ap.add_argument("--out", metavar="DIR", help="output folder (must be outside the repo)")
    ap.add_argument("--slug", help="short name for the output folder (default: from the goal)")
    ap.add_argument("--dry-run", action="store_true", help="print the brief and claims instead of writing them")
    ap.add_argument("--fingerprint", action="store_true", help="print the change's fingerprint and exit")
    ap.add_argument("--fp-ignore", metavar="REGEX",
                    help="notes files (.md .markdown .txt .rst) the fingerprint leaves out; a match on any other "
                    "changed path is refused. Default $" + FP_IGNORE_ENV + ", else none")
    ap.add_argument("--judge", metavar="ROUND_FOLDER",
                    help="after the last round, once committed: write judge-brief.md, Commit line prefilled")
    args = ap.parse_args(argv)
    try:
        if args.judge:
            target, head, ign = judge_brief(args.judge)
            print(fp_ignore_line("", ign).replace("(from --fp-ignore)", "(as recorded in the brief)"))
            print(f"WROTE {target} (Commit: {head})")
            print("NOTE: the ruling covers Base..Commit exactly. If anything is committed after it, attack and rule again.")
            print(f'NEXT: a NEW agent (the model you trust as judge), prompt: "Read {target} in full and do what it says."')
            return 0
        if not args.base:
            raise Refusal("--base is required")
        if args.fingerprint:
            ign = fp_ignore(args.fp_ignore)
            print(fp_ignore_line(args.fp_ignore, ign), file=sys.stderr)
            print(fingerprint(snapshot(Path(args.repo).expanduser().resolve(), args.base, args.head), ign))
            return 0
        text, claims, out, err, code = build(args)
        err.insert(0, fp_ignore_line(args.fp_ignore, fp_ignore(args.fp_ignore)))
        for e in err:
            print(e, file=sys.stderr)
        if args.dry_run:
            print(text)
            print("\n=== claims.md (phase 2, written beside brief.md) ===\n")
            print(claims)
            return code
        target = out / "brief.md"
        if target.exists():
            raise Refusal(f"{target} already exists: a new round gets a new folder (--round N, or another --out)")
        out.mkdir(parents=True, exist_ok=True)
        (out / MARKER).write_text("fresh-attack output folder\n")
        (out / "probes").mkdir(exist_ok=True)
        target.write_text(text)
        (out / "claims.md").write_text(claims)
        print(f"WROTE {target}")
        print(f"WROTE {out / 'claims.md'} (phase 2: the reviewer opens it after its phase-1 findings)")
        print("LENSES: " + ", ".join(re.findall(r"^### \d+\. (.+)$", text, re.M)))
        print(f'NEXT: a NEW agent (your strongest model), prompt: "Read {target} in full and do what it says. '
              f'Write your report to {out / "REPORT.md"} and return it." (nothing else in the prompt)')
        return code
    except Refusal as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
