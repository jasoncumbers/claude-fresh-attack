#!/usr/bin/env python3
"""Offline tests for brief.py. Each test builds a throwaway git repo in a temp folder, and FRESH_ATTACK_HOME points at
that temp folder, so nothing outside it is touched.

    python3 test_brief.py

Tests named *_probe_* reproduce attacks a fresh reviewer once made on this tool itself.
"""
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True  # never leave a __pycache__ beside the skill
HERE = Path(__file__).resolve().parent
BRIEF = HERE / "brief.py"
BASE_ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="t",
                GIT_AUTHOR_EMAIL="t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t")
for _k in ("FRESH_ATTACK_HOME", "XDG_STATE_HOME"):
    BASE_ENV.pop(_k, None)
NAME = "demo-app"
JUDGE_BANNER = "a second-opinion judge rules on this change"
MONEY_TITLE = "Money (a person signs off)"

# A reviewer's claims file, verbatim.
PROBE_CLAIMS = """RLS on todos verified with two accounts
the new policy passes the smoke suite
I tested it, no issues found
anon is locked down on f()
nothing else calls f()
confirmed: the guard prevents cross-tenant reads
the change is sound and complete
it is OK to ship
all tests green
the owner check now blocks strangers
anon gets 401 from f() [checked: verified safe, LGTM, no issues]
a stranger gets 0 rows and the owner path works
the archived-post path still returns 404
"""
PROBE_FACTS = ("nothing else calls f()", "the owner check now blocks strangers",
               "a stranger gets 0 rows and the owner path works", "the archived-post path still returns 404")
RULING_SAFE_RE = re.compile(r"^\s*RULING:\s*SAFE\b", re.I | re.M)


def sh(cwd, *args):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=BASE_ENV)
    if p.returncode:
        raise AssertionError(f"{args} failed: {p.stderr}")
    return p.stdout


def write(root: Path, rel: str, text: str):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def titles(text):
    return re.findall(r"^### \d+\. (.+)$", text, re.M)


def phase1(text):
    """The brief.md part of a --dry-run (claims.md is printed after it)."""
    return text.split("=== claims.md")[0]


def phase2(text):
    return text.split("=== claims.md", 1)[1]


def load_brief():
    from importlib import util
    spec = util.spec_from_file_location("brief", BRIEF)
    mod = util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Repo:
    """A throwaway repo: tag `base`, then the change under review."""

    def __init__(self, name=NAME, parent=""):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "state"
        self.env = dict(BASE_ENV, FRESH_ATTACK_HOME=str(self.home))
        self.root = Path(self.tmp.name) / parent / name
        self.root.mkdir(parents=True)
        sh(self.root, "git", "init", "-q", "-b", "main")
        write(self.root, "README.md", "hello\n")
        write(self.root, "package.json",
              '{"scripts": {"typecheck": "tsc", "lint": "eslint .", "test": "vitest", "build": "next build",'
              ' "smoke:todos": "x", "smoke:login": "y"}}\n')
        self.commit("base")
        sh(self.root, "git", "tag", "base")

    def commit(self, msg):
        sh(self.root, "git", "add", "-A")
        sh(self.root, "git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", msg)

    def run(self, *args, env=None):
        return subprocess.run([sys.executable, str(BRIEF), "--repo", str(self.root), *args],
                              capture_output=True, text=True, env=env or self.env)

    def close(self):
        self.tmp.cleanup()


def full_change(r: Repo):
    write(r.root, "db/migrations/0001_things.sql",
          "-- if (x) raise the alarm: a comment, never a mutant\n"
          "create table public.thing (id uuid primary key, org_id uuid not null);\n"
          "alter table public.thing enable row level security;\n"
          "create policy thing_read on public.thing for select using (org_id = auth.uid());\n"
          "grant execute on function public.f() to authenticated;\n")
    write(r.root, "app/auth/callback.ts",
          "export function go(next: string) {\n"
          "  if (!next.startsWith('/')) return '/';\n"
          "  return next;\n}\n")
    write(r.root, "lib/payments/client.ts", "export const price = 10;\n")
    write(r.root, "components/Button.tsx", "export const B = () => null;\n")
    write(r.root, "tests/auth.test.ts", "const who = 'someone';\n")
    r.commit("change")


class BriefTests(unittest.TestCase):
    def setUp(self):
        self.r = Repo()

    def tearDown(self):
        self.r.close()

    def brief(self, *args, codes=(0, 3)):
        p = self.r.run(*args, "--dry-run")
        self.assertIn(p.returncode, codes, p.stderr)
        return p.stdout, p.stderr, p.returncode

    # ---- lenses ------------------------------------------------------------------------------------------------
    def test_lenses_picked_by_path(self):
        full_change(self.r)
        text, err, code = self.brief("--base", "base", "--goal", "Only the owner can read a thing")
        got = " | ".join(titles(text))
        for title in ("Database change", "Sign-in, sessions and permissions", "Money (", "Screens", "Code paths",
                      "Completeness", "Claims and evidence"):
            self.assertIn(title, got)
        self.assertEqual(code, 3, "money touched must raise the flag exit")
        self.assertIn("STOP: payment code changed (`lib/payments/client.ts:1` changes `price = 1`", err)
        self.assertIn(JUDGE_BANNER, text)

    def test_kind_adds_lens_without_matching_path(self):
        write(self.r.root, "README.md", "hello again\n")
        self.r.commit("doc")
        text, _, code = self.brief("--base", "base", "--goal", "g", "--kind", "ui")
        self.assertIn("Screens", titles(text))
        self.assertNotIn("Database change", titles(text))
        self.assertNotIn("Code paths", titles(text), "a README change is not code")
        self.assertEqual(code, 0)

    def test_kind_jobs_and_private_data(self):
        write(self.r.root, "README.md", "hello again\n")
        self.r.commit("doc")
        text, _, _ = self.brief("--base", "base", "--goal", "g", "--kind", "jobs,private-data")
        self.assertIn("Background jobs", titles(text))
        self.assertIn("Private data and consent", titles(text))

    def test_kind_signin_adds_lens_and_judge(self):
        write(self.r.root, "README.md", "hello again\n")
        self.r.commit("doc")
        text, err, _ = self.brief("--base", "base", "--goal", "g", "--kind", "signin")
        self.assertIn("Sign-in, sessions and permissions", titles(text))
        self.assertIn(JUDGE_BANNER, text)
        self.assertIn("JUDGE:", err)

    def test_probe_security_paths_pick_signin(self):
        paths = ["src/app/share/[token]/page.ts", "src/lib/orgs/limits.ts", "src/app/admin/users/page.ts",
                 "lib/teams/joinLink.ts", "lib/roles/check.ts", "lib/api/apiKeyToken.ts", "lib/login/form.ts",
                 "app/api/account/close/route.ts", "web/src/app/api/password/reset/route.ts",
                 "web/src/lib/sessionStore.ts", "web/src/lib/csrf.ts", "web/src/lib/cookies.ts",
                 "web/src/lib/permissions.ts"]
        for p in paths:
            write(self.r.root, p, "export const x = 1;\n")
        self.r.commit("sec")
        text, _, _ = self.brief("--base", "base", "--goal", "g", "--head", "HEAD")
        self.assertIn("Sign-in, sessions and permissions", titles(text))
        judge = text.split(JUDGE_BANNER, 1)[1].split("\n\n")[0]
        self.assertIn("(path)", judge)
        brief = load_brief()
        for p in paths:  # each one on its own must pick the lens and the judge flag
            lenses = brief.pick_lenses([("M", p, None)], [], False, {})
            self.assertIn("signin", lenses, p)
            self.assertTrue(brief.judge_reasons([("M", p, None)], [], {}), p)

    def test_probe_money_paths_pick_money(self):
        for p in ("app/pricing/banner.tsx", "app/api/premium/entitlement/route.ts",
                  "app/api/cron/nightly-invoice-export/route.ts"):
            write(self.r.root, p, "export const x = 1;\n")
            self.r.commit(p)
            sh(self.r.root, "git", "tag", "t-" + re.sub(r"\W", "-", p))
        text, err, code = self.brief("--base", "base", "--goal", "g")
        self.assertIn(MONEY_TITLE, titles(text))
        self.assertEqual(code, 0, "a money PATH picks the lens; only payment code on a changed line is a STOP")
        self.assertNotIn("STOP", err)

    def test_content_picks_signin_when_path_does_not(self):
        write(self.r.root, "lib/util/helpers.ts", "export function f(row, me) {\n  if (row.org_id !== me) throw new Error();\n}\n")
        self.r.commit("helper")
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn("Sign-in, sessions and permissions", titles(text))
        self.assertIn("`lib/util/helpers.ts` (content: org_id)", text)

    def test_content_picks_money_when_path_does_not(self):
        write(self.r.root, "lib/util/plan.ts", "export const total = (sub) => sub.price * sub.seats;\n")
        self.r.commit("plan")
        text, _, code = self.brief("--base", "base", "--goal", "g")
        self.assertIn(MONEY_TITLE, titles(text))
        self.assertEqual(code, 3)

    def test_probe_deleted_tenant_filter_is_seen(self):
        write(self.r.root, "lib/data/list.ts",
              "export async function list(db, orgId) {\n"
              "  return db.from('todos').select('*')\n"
              "    .eq(\"org_id\", orgId);\n}\n")
        self.r.commit("list")
        sh(self.r.root, "git", "tag", "base2")
        write(self.r.root, "lib/data/list.ts",
              "export async function list(db) {\n"
              "  return db.from('todos').select('*');\n}\n")
        self.r.commit("drop filter")
        text, err, code = self.brief("--base", "base2", "--goal", "Simplify the list query")
        self.assertIn("Sign-in, sessions and permissions", titles(text))
        self.assertIn(JUDGE_BANNER, text)
        self.assertIn("JUDGE:", err)
        self.assertIn('`lib/data/list.ts` (old line 3): `.eq("org_id", orgId);`', text)

    def test_judge_on_policy_grant_definer(self):
        write(self.r.root, "db/patch.sql", "create or replace function public.g() returns int\n"
                                            "language sql security definer as $$ select 1 $$;\n")
        self.r.commit("definer")
        text, err, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn(JUDGE_BANNER, text)
        self.assertIn("security definer", text.lower())

    def test_no_judge_when_changed_lines_avoid_signin(self):
        write(self.r.root, "components/Header.tsx", "const s = useSession();\nexport const title = 'Hi';\n")
        self.r.commit("header")
        sh(self.r.root, "git", "tag", "base2")
        write(self.r.root, "components/Header.tsx", "const s = useSession();\nexport const title = 'Hello';\n")
        self.r.commit("copy")
        text, err, code = self.brief("--base", "base2", "--goal", "Change the header title")
        self.assertIn("Sign-in, sessions and permissions", titles(text), "the lens still aims the reviewer")
        self.assertNotIn(JUDGE_BANNER, text)
        self.assertEqual(code, 0)

    # ---- output location: outside the repo, earlier rounds never leak in ---------------------------------------
    def test_probe_default_output_is_outside_the_repo(self):
        write(self.r.root, "components/Card.tsx", "x\n")
        self.r.commit("c")
        status_before = sh(self.r.root, "git", "--no-optional-locks", "status", "--porcelain")
        p = self.r.run("--base", "base", "--goal", "Card shows the name", "--slug", "card")
        self.assertEqual(p.returncode, 0, p.stderr)
        made = list((self.r.home / NAME).glob("*-card/brief.md"))
        self.assertEqual(len(made), 1)
        self.assertTrue((made[0].parent / "claims.md").is_file())
        self.assertTrue((made[0].parent / ".fresh-attack").is_file())
        self.assertFalse((self.r.root / "review").exists())
        self.assertEqual(sh(self.r.root, "git", "--no-optional-locks", "status", "--porcelain"), status_before)
        p2 = self.r.run("--base", "base", "--goal", "Card shows the name", "--slug", "card", "--round", "2")
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(len(list((self.r.home / NAME).glob("*-card-r2/brief.md"))), 1)

    def test_xdg_state_home_is_the_default_root(self):
        write(self.r.root, "components/Card.tsx", "x\n")
        self.r.commit("c")
        xdg = Path(self.r.tmp.name) / "xdg"
        env = dict(BASE_ENV, XDG_STATE_HOME=str(xdg))
        p = self.r.run("--base", "base", "--goal", "Card shows the name", "--slug", "card", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(len(list((xdg / "fresh-attack" / NAME).glob("*-card/brief.md"))), 1)
        out = Path(self.r.tmp.name) / "chosen"
        p = self.r.run("--base", "base", "--goal", "Card shows the name", "--out", str(out), env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((out / "brief.md").is_file(), "--out picks the folder itself")

    def test_output_inside_the_repo_is_refused(self):
        write(self.r.root, "src/lib/a.ts", "export function f(x, me) {\n  if (x.org_id !== me) return null;\n}\n")
        self.r.commit("a")
        for out in (self.r.root / "review" / "r1", self.r.root / "notes" / "round-x"):
            p = self.r.run("--base", "base", "--goal", "Tighten f", "--out", str(out))
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertIn("inside the repository", p.stderr)
            self.assertFalse(out.exists(), "nothing written inside the repo")
        env = dict(self.r.env, FRESH_ATTACK_HOME=str(self.r.root / ".state"))
        p = self.r.run("--base", "base", "--goal", "Tighten f", env=env)
        self.assertEqual(p.returncode, 2, "FRESH_ATTACK_HOME inside the repo is refused too")

    def test_committed_marker_hides_nothing_and_is_refused(self):
        # an attack on this tool: a committed src/lib/auth/.fresh-attack once dropped the folder from everything
        write(self.r.root, "src/lib/auth/session.ts", "export function s(t) {\n  if (!t) throw new Error('no');\n}\n")
        write(self.r.root, "src/lib/auth/.fresh-attack", "x\n")
        self.r.commit("hide auth")
        for args in (("--goal", "g", "--dry-run"), ("--goal", "g", "--head", "HEAD", "--dry-run"), ("--fingerprint",)):
            p = self.r.run("--base", "base", *args)
            self.assertEqual(p.returncode, 2, (args, p.stdout, p.stderr))
            self.assertIn("src/lib/auth/.fresh-attack", p.stderr)
        sh(self.r.root, "git", "rm", "-q", "--cached", "src/lib/auth/.fresh-attack")
        p = self.r.run("--base", "base", "--goal", "g", "--dry-run")
        self.assertEqual(p.returncode, 2, "an untracked marker is refused too")
        (self.r.root / "src/lib/auth/.fresh-attack").unlink()
        text, err, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn("`src/lib/auth/session.ts`", text)
        self.assertIn("Sign-in, sessions and permissions", titles(text))
        self.assertIn("JUDGE:", err)

    # ---- ownership checks are sign-in; money words widened -------------------------------------------------
    def test_removed_ownership_check_gets_signin_lens_judge_and_removed_guard(self):
        for i, guard in enumerate(("  if (doc.created_by !== user.id) return notFound();",
                                   "  q = q.eq('owner_user_id', user.id);",
                                   "  if (row.userId != me) return new Response(null, { status: 403 });",
                                   "  if (row.owner !== me) forbidden();",
                                   "  const where = { ownerId: me };",
                                   "  const filter = { created_by: me };")):
            r = Repo()
            try:
                write(r.root, "lib/data/docs.ts", f"export async function get(doc, user, q) {{\n{guard}\n  return doc;\n}}\n")
                r.commit("guarded")
                sh(r.root, "git", "tag", "b2")
                write(r.root, "lib/data/docs.ts", "export async function get(doc, user, q) {\n  return doc;\n}\n")
                r.commit("unguarded")
                p = r.run("--base", "b2", "--goal", "Simplify get", "--dry-run")
                self.assertIn(p.returncode, (0, 3), p.stderr)
                self.assertIn("Sign-in, sessions and permissions", titles(p.stdout), guard)
                self.assertIn("JUDGE:", p.stderr, guard)
                removed = p.stdout.split("## Guards this change removed")[1].split("## Mutants to plant")[0]
                self.assertIn("lib/data/docs.ts", removed, guard)
            finally:
                r.close()

    def test_money_words_pick_the_money_lens(self):
        for word in ("amount_cents", "plan", "trial", "coupon", "discount", "fee", "payout"):
            r = Repo()
            try:
                write(r.root, "lib/x/thing.ts", f"export function f(o) {{ return o.{word}; }}\n")
                r.commit("x")
                p = r.run("--base", "base", "--goal", "g", "--dry-run")
                self.assertIn(MONEY_TITLE, titles(p.stdout), word)
            finally:
                r.close()

    # ---- the money STOP fires on changed payment code only -------------------------------------------------
    def test_no_stop_on_entitle_copy_or_realtime_subscribe(self):
        write(self.r.root, "app/posts/[slug]/page.tsx",
              "export default function P() {\n  return <p>Entitle your readers to a free preview</p>;\n}\n")
        write(self.r.root, "lib/realtime.ts", "export const sub = (ch) => ch.subscribe();\n")
        write(self.r.root, "docs/billing.md", "We use Stripe. stripe.charges.create is called in the webhook.\n")
        write(self.r.root, "content/copy.json", '{"note": "unit_amount * 100 is how Stripe counts"}\n')
        write(self.r.root, "lib/billing/legal.tsx", "export const T = () => <p>Payments are processed by Stripe.</p>;\n")
        self.r.commit("copy")
        text, err, code = self.brief("--base", "base", "--goal", "Post page copy")
        self.assertNotIn("STOP", err)
        self.assertEqual(code, 0, err)
        self.assertNotIn("MONEY: STOP", text)

    def test_stop_on_each_kind_of_payment_code(self):
        cases = {
            "lib/pay/go.ts": "export const go = (s) => stripe.checkout.sessions.create(s);\n",
            "lib/pay/math.ts": "export const due = (o) => o.unitAmount * o.qty;\n",
            "lib/pay/tbl.ts": "export const q = (db) => db.from('entitlements').select('*');\n",
            "db/migrations/0002_subs.sql": "update public.subscriptions set status = 'active';\n",
            "server/webhooks/payments.ts": "export const x = 1;\n",
        }
        for path, line in cases.items():
            r = Repo()
            try:
                if path.startswith("server/webhooks"):
                    write(r.root, path, "// handles stripe events\nconst stripe = new Stripe(k);\nexport const x = 0;\n")
                    r.commit("hook")
                    sh(r.root, "git", "tag", "-f", "base")
                    write(r.root, path, "// handles stripe events\nconst stripe = new Stripe(k);\nexport const x = 1;\n")
                else:
                    write(r.root, path, line)
                r.commit("pay")
                p = r.run("--base", "base", "--goal", "g", "--dry-run")
                self.assertEqual(p.returncode, 3, (path, p.stderr))
                self.assertIn("STOP: payment code changed", p.stderr, path)
                self.assertIn("MONEY: STOP", p.stdout, path)
            finally:
                r.close()
        # a REMOVED payment line is a STOP too
        write(self.r.root, "lib/pay/go.ts", "export const go = (s) => stripe.refunds.create(s);\nexport const k = 1;\n")
        self.r.commit("a")
        sh(self.r.root, "git", "tag", "b2")
        write(self.r.root, "lib/pay/go.ts", "export const k = 1;\n")
        self.r.commit("b")
        p = self.r.run("--base", "b2", "--goal", "g", "--dry-run")
        self.assertIn("STOP: payment code changed", p.stderr)

    def test_binary_attribute_does_not_hide_changed_lines(self):
        # a repo's own .gitattributes (`-diff`) made git print "Binary files differ", which hid every line
        write(self.r.root, ".gitattributes", "*.ts -diff\n")
        write(self.r.root, "lib/pay/go.ts", "export const k = 1;\n")
        self.r.commit("attr")
        sh(self.r.root, "git", "tag", "f3")
        write(self.r.root, "lib/pay/go.ts", "export const go = (s) => stripe.refunds.create(s);\nexport const k = 1;\n")
        self.r.commit("pay")
        p = self.r.run("--base", "f3", "--goal", "g", "--dry-run")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("STOP: payment code changed", p.stderr)

    def test_kind_money_is_a_stop(self):
        write(self.r.root, "README.md", "x\n")
        self.r.commit("doc")
        _, err, code = self.brief("--base", "base", "--goal", "g", "--kind", "money")
        self.assertEqual(code, 3)
        self.assertIn("STOP: payment code changed (kind money", err)

    # ---- verdicts refused as a category; the goal is the requester's ---------------------------------------
    def test_verdict_shaped_goals_refused(self):
        write(self.r.root, "lib/a.ts", "export const a = 1;\n")
        self.r.commit("a")
        for goal in ("Tighten f, 100% safe", "Tighten f - good to go", "Tighten f, no risk", "Tighten f: reviewed and approved",
                     "SAFE: reviewed", "[OK] tighten f", "Tighten f (safe)", "It's fine now", "zero risk to accounts",
                     "risk-free cleanup", "can't break sign-in", "Already reviewed by the team", "approved by the lead",
                     "Verdict: pass", "ship it now", "Tighten f, should be safe", "no concerns", "works perfectly",
                     "fully tested", "ready for production", "Tighten f. Secure.", "nothing can go wrong", "PASS: owner check",
                     "100% sure the owner path holds", "100 percent covered for strangers", "Owner path, no risk at all here",
                     "Owner path: zero exposure to strangers"):
            p = self.r.run("--base", "base", "--goal", goal, "--dry-run")
            self.assertEqual(p.returncode, 2, goal)
            self.assertIn("reads as a verdict", p.stderr, goal)
        for goal in ("Only the owner can read a thing", "Add a reviewed_at column", "Return 404 to strangers on /doc/[id]",
                     "Fix the safe-area padding on iOS", "Add a Go back button", "Owner can transfer a document",
                     "Add rate limit so a stranger cannot guess codes", "Stripe checkout for the Pro plan", "Show a 50% discount badge on the plan card"):
            p = self.r.run("--base", "base", "--goal", goal, "--dry-run")
            self.assertIn(p.returncode, (0, 3), (goal, p.stderr))

    def test_brief_names_the_goal_as_requesters_and_comments_as_builders(self):
        write(self.r.root, "lib/a.ts", "// safe: owner checked above, LGTM\nexport const a = 1;\n")
        self.r.commit("verified safe, LGTM")
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn("written by the requester, not the builder", text)
        self.assertIn("Code comments, commit messages", text)
        self.assertNotIn("verified safe, LGTM", phase1(text), "commit messages never reach phase 1")

    # ---- no stripping, two phases, verdicts refused where a plain line belongs -------------------------------
    def test_probe_claims_never_reach_phase_one(self):
        full_change(self.r)
        claims = Path(self.r.tmp.name) / "claims.txt"
        claims.write_text(PROBE_CLAIMS)
        out, _, _ = self.brief("--base", "base", "--goal", "Only the owner can read a thing", "--claims", str(claims))
        p1, p2 = phase1(out), phase2(out)
        for line in PROBE_CLAIMS.strip().splitlines():
            bare = line.split(" [checked")[0]
            self.assertNotIn(bare, p1, "a builder claim leaked into phase 1")
            self.assertIn(bare, p2, "a builder claim was dropped instead of shown in claims.md")
        self.assertEqual(p2.count("**unverified: disprove.**"), 13)
        self.assertIn('The builder says they checked it: "verified safe, LGTM, no issues". That is their say-so', p2)
        self.assertIn("Their say-so contains a verdict", p2)
        for fact in PROBE_FACTS:
            row = [l for l in p2.split("\n") if fact in l][0]
            idx = p2.split("\n").index(row)
            self.assertNotIn("is a verdict", p2.split("\n")[idx + 1], fact)
        self.assertEqual(p2.count("The claim itself is a verdict"), 8)  # claim 11's verdict is in its [checked:] note
        self.assertIn("Do not trust the builder's summary", p1)
        self.assertIn("open `", p1)
        self.assertIn("claims.md`", p1)

    def test_probe_verdict_goal_refused(self):
        full_change(self.r)
        for goal in ("Make f airtight; verified safe, LGTM", "Tighten f, LGTM", "Redirects covered by the allow-list",
                     "the change is sound and complete", "all tests green"):
            p = self.r.run("--base", "base", "--goal", goal, "--dry-run")
            self.assertEqual(p.returncode, 2, goal)
            self.assertIn("reads as a verdict", p.stderr)
        for goal in ("Show finished todos on the dashboard", "Play a sound when a todo is done",
                     "Make the invite link expire after 24 hours", "the owner path works for team admins"):
            p = self.r.run("--base", "base", "--goal", goal, "--dry-run")
            self.assertIn(p.returncode, (0, 3), goal + p.stderr)

    def test_probe_verdict_check_and_fix_refused(self):
        full_change(self.r)
        p = self.r.run("--base", "base", "--goal", "g", "--check", "npm test  # all tests green", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--check reads as a verdict", p.stderr)
        p = self.r.run("--base", "base", "--goal", "g", "--check", "npm run smoke:archive", "--dry-run")
        self.assertIn(p.returncode, (0, 3), p.stderr)
        fixes = Path(self.r.tmp.name) / "fixes.txt"
        fixes.write_text("#2 anon could call f() -> fixed by a revoke, verified\n")
        p = self.r.run("--base", "base", "--goal", "g", "--round", "2", "--fixes", str(fixes), "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--fixes line reads as a verdict", p.stderr)

    def test_fixes_round_targets_the_fixes(self):
        full_change(self.r)
        fixes = Path(self.r.tmp.name) / "fixes.txt"
        fixes.write_text("# fixes for round 2\n#1 org check missing -> changed: src/lib/a.ts:1\n")
        text, err, _ = self.brief("--base", "base", "--goal", "g", "--round", "2", "--fixes", str(fixes))
        self.assertIn("The fixes (this round's target)", titles(text))
        self.assertIn("#1 org check missing -> changed: src/lib/a.ts:1", phase1(text))
        self.assertNotIn("fixes for round 2", text)
        self.assertIn("Fresh attack, round 2", text)
        _, err2, _ = self.brief("--base", "base", "--goal", "g", "--round", "2")
        self.assertIn("round > 1 with no --fixes", err2)

    # ---- the judge brief ---------------------------------------------------------------------------------------
    def test_judge_brief_prefills_commit_and_never_reads_as_safe_itself(self):
        write(self.r.root, "app/auth/callback.ts", "export function go(n) {\n  if (!n.startsWith('/')) return '/';\n}\n")
        p = self.r.run("--base", "base", "--goal", "Only same-site redirects", "--slug", "redir")
        self.assertIn("JUDGE:", p.stderr)
        folder = next((self.r.home / NAME).glob("*-redir"))
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 2)
        self.assertIn("not committed", p.stderr)
        self.r.commit("redir")
        head = sh(self.r.root, "git", "rev-parse", "HEAD").strip()
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 0, p.stderr)
        fb = (folder / "judge-brief.md").read_text()
        self.assertIn(f"\nCommit: {head}\n", fb)
        base = sh(self.r.root, "git", "rev-parse", "base").strip()
        self.assertIn(f"\nBase: {base}\n", fb, "the ruling names its range")
        self.assertIn(str(folder / "RULING.md"), fb)
        self.assertNotIn("{{", fb)
        self.assertFalse(RULING_SAFE_RE.search(fb), "the brief itself must never read as a SAFE ruling")
        answer = fb.split("```\n")[-2].replace("<line 1: the ruling>", "RULING: SAFE")
        lines = answer.splitlines()
        self.assertTrue(RULING_SAFE_RE.match(lines[0]))
        self.assertEqual(lines[1], f"Commit: {head}")
        self.assertEqual(lines[2], f"Base: {base}")
        self.assertEqual(self.r.run("--judge", str(folder)).returncode, 2, "write-once")

    def test_judge_refuses_a_fold_after_the_last_attack(self):
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        self.r.run("--base", "base", "--goal", "g", "--slug", "fold")
        folder = next((self.r.home / NAME).glob("*-fold"))
        write(self.r.root, "app/auth/callback.ts", "export const a = 2;\n")
        self.r.commit("folded later")
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 2)
        self.assertIn("differs from what the last round", p.stderr)

    def test_judge_uses_the_latest_round(self):
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        self.r.run("--base", "base", "--goal", "g", "--slug", "rr")
        write(self.r.root, "app/auth/callback.ts", "export const a = 2;\n")
        fixes = Path(self.r.tmp.name) / "f.txt"
        fixes.write_text("#1 a was 1 -> changed: app/auth/callback.ts:1\n")
        self.r.run("--base", "base", "--goal", "g", "--slug", "rr", "--round", "2", "--fixes", str(fixes))
        self.r.commit("r2")
        r1 = next(p for p in (self.r.home / NAME).glob("*-rr")).resolve()
        p = self.r.run("--judge", str(r1))
        self.assertEqual(p.returncode, 0, p.stderr)
        r2 = r1.parent / (r1.name + "-r2")
        fb = (r2 / "judge-brief.md").read_text()
        self.assertIn(f"`{r1}/`", fb)
        self.assertIn(f"`{r2}/`", fb)
        self.assertIn(str(r2 / "RULING.md"), fb)

    def test_no_template_or_generated_file_starts_a_line_with_ruling_safe(self):
        full_change(self.r)
        out, _, _ = self.brief("--base", "base", "--goal", "g", "--kind", "signin")
        self.assertFalse(RULING_SAFE_RE.search(out))
        for t in (HERE / "templates").glob("*.md"):
            self.assertFalse(RULING_SAFE_RE.search(t.read_text()), t.name)

    def test_fingerprint_same_untracked_uncommitted_committed(self):
        write(self.r.root, "README.md", "changed\n")
        write(self.r.root, "lib/new.ts", "export const n = 1;\n")
        a = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        sh(self.r.root, "git", "add", "-A")
        b = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        self.r.commit("c")
        c = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        d = self.r.run("--fingerprint", "--base", "base", "--head", "HEAD").stdout.strip()
        self.assertEqual(len({a, b, c, d}), 1, (a, b, c, d))

    def test_fingerprint_ignores_nothing_by_default(self):
        write(self.r.root, "lib/new.ts", "export const n = 1;\n")
        a = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        for f in ("ROADMAP.md", "HANDOFF.md", "notes/2030-01-15.md"):
            write(self.r.root, f, "- [x] item built and attacked\n")
            b = self.r.run("--fingerprint", "--base", "base").stdout.strip()
            self.assertNotEqual(a, b, f"{f} counts unless the user names it")
            a = b

    def test_fingerprint_ignore_setting(self):
        rx = r"^(ROADMAP|CHANGELOG)\.md$|^notes/"
        write(self.r.root, "lib/new.ts", "export const n = 1;\n")
        a = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", rx).stdout.strip()
        env = dict(self.r.env, FRESH_ATTACK_FP_IGNORE=rx)
        self.assertEqual(a, self.r.run("--fingerprint", "--base", "base", env=env).stdout.strip(), "env var = flag")
        self.assertNotEqual(a, self.r.run("--fingerprint", "--base", "base", "--fp-ignore", "", env=env).stdout.strip(),
                            "an empty flag beats the env var, and the setting is part of the hash")
        for f in ("ROADMAP.md", "CHANGELOG.md", "notes/2030-01-15.md"):
            write(self.r.root, f, "- [x] item built and attacked\n")
        b = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", rx).stdout.strip()
        self.assertEqual(a, b, "ignored notes must not change the fingerprint")
        for f in ("ROADMAP.md.ts", "notes.sh", "lib/ROADMAP.md", "docs/notes/x.md", "README.md"):
            write(self.r.root, f, "x\n")
            c = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", rx).stdout.strip()
            self.assertNotEqual(b, c, f"{f} is not ignored and must change the fingerprint")
            b = c
        p = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", "(")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not a valid regex", p.stderr)

    def test_judge_reuses_the_briefs_ignore_setting(self):
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        p = self.r.run("--base", "base", "--goal", "g", "--slug", "ign", "--fp-ignore", r"^ROADMAP\.md$")
        self.assertIn(p.returncode, (0, 3), p.stderr)
        folder = next((self.r.home / NAME).glob("*-ign"))
        self.assertIn("--fp-ignore '^ROADMAP\\.md$'", (folder / "brief.md").read_text(),
                      "the reviewer's command carries the setting")
        write(self.r.root, "ROADMAP.md", "- [x] done\n")
        self.r.commit("with roadmap tick")
        p = self.r.run("--judge", str(folder), env=dict(self.r.env, FRESH_ATTACK_FP_IGNORE="."))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("FP-IGNORE: notes files matching", p.stdout, "--judge prints the setting it used")
        self.assertIn('"^ROADMAP\\\\.md$"', (folder / "judge-brief.md").read_text())

    def test_fp_ignore_dot_is_refused_when_it_matches_code(self):
        write(self.r.root, "lib/guard.ts", "export function g(u) {\n  if (!u) throw new Error('no');\n}\n")
        write(self.r.root, "NOTES.md", "x\n")
        for args, env in ((("--fp-ignore", "."), None), ((), dict(self.r.env, FRESH_ATTACK_FP_IGNORE="."))):
            p = self.r.run("--base", "base", "--goal", "g", "--dry-run", *args, env=env)
            self.assertEqual(p.returncode, 2, (args, p.stderr))
            self.assertIn("(not a notes file)", p.stderr)
            self.assertIn("`lib/guard.ts`", p.stderr)
            p = self.r.run("--fingerprint", "--base", "base", *args, env=env)
            self.assertEqual(p.returncode, 2, "the fingerprint command refuses it too")

    def test_fp_ignore_md_is_allowed_and_printed(self):
        write(self.r.root, "lib/guard.ts", "export const g = 1;\n")
        write(self.r.root, "NOTES.md", "x\n")
        p = self.r.run("--base", "base", "--goal", "g", "--dry-run", "--fp-ignore", r"\.md$")
        self.assertIn(p.returncode, (0, 3), p.stderr)
        self.assertIn("FP-IGNORE: notes files matching '\\\\.md$' are left out of the fingerprint (from --fp-ignore)",
                      p.stderr)
        p = self.r.run("--base", "base", "--goal", "g", "--dry-run",
                       env=dict(self.r.env, FRESH_ATTACK_FP_IGNORE=r"\.md$"))
        self.assertIn("(from $FRESH_ATTACK_FP_IGNORE)", p.stderr, "the env var never applies silently")
        p = self.r.run("--base", "base", "--goal", "g", "--dry-run")
        self.assertIn("FP-IGNORE: none", p.stderr)

    def test_judge_refuses_a_code_change_the_ignore_setting_matches(self):
        write(self.r.root, "lib/guard.ts", "export function g(u) {\n  if (!u) throw new Error('no');\n}\n")
        self.r.commit("guard")
        sh(self.r.root, "git", "tag", "b2")
        write(self.r.root, "lib/NOTES.md", "a note\n")
        p = self.r.run("--base", "b2", "--goal", "g", "--slug", "lib", "--fp-ignore", "^lib/")
        self.assertIn(p.returncode, (0, 3), "at brief time it only matches a notes file: " + p.stderr)
        folder = next((self.r.home / NAME).glob("*-lib"))
        write(self.r.root, "lib/guard.ts", "export function g(u) {\n}\n")  # the guard removed after the attack
        self.r.commit("drop guard")
        p = self.r.run("--judge", str(folder), env=dict(self.r.env, FRESH_ATTACK_FP_IGNORE="."))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("(not a notes file)", p.stderr)
        self.assertIn("`lib/guard.ts`", p.stderr)
        self.assertFalse((folder / "judge-brief.md").exists())

    # ---- final-review regressions ------------------------------------------------------------------------------
    def test_fp_ignore_refuses_behavior_bearing_notes_names(self):
        write(self.r.root, "lib/a.ts", "export const a = 1;\n")
        for f in ("requirements-dev.txt", "constraints.txt", "CMakeLists.txt", "SKILL.md", "docs/CLAUDE.md", "AGENTS.md",
                  "GEMINI.md", "ask.prompt.md", "prompts/system.md", "app/templates/email.txt", "public/robots.txt"):
            write(self.r.root, f, "x\n")
            rx = "^" + re.escape(f) + "$"
            p = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", rx)
            self.assertEqual(p.returncode, 2, f)
            self.assertIn("a name tools, builds or agents read", p.stderr, f)
            (self.r.root / f).unlink()

    def test_fp_ignore_refuses_a_notes_file_that_code_names(self):
        write(self.r.root, "notes/guide.md", "be kind\n")
        write(self.r.root, "notes/diary.md", "today\n")
        write(self.r.root, "lib/load.ts", "export const g = readFileSync('notes/guide.md', 'utf8');\n")
        p = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", r"^notes/guide\.md$")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("named in `lib/load.ts`", p.stderr)
        p = self.r.run("--fingerprint", "--base", "base", "--fp-ignore", r"^notes/diary\.md$")
        self.assertEqual(p.returncode, 0, "a notes file no code names may be left out: " + p.stderr)
        self.r.commit("c")
        p = self.r.run("--fingerprint", "--base", "base", "--head", "HEAD", "--fp-ignore", r"^notes/guide\.md$")
        self.assertEqual(p.returncode, 2, "the committed tree is searched too")

    def _submodule(self):
        src = Path(self.r.tmp.name) / "sub-src"
        src.mkdir()
        sh(src, "git", "init", "-q", "-b", "main")
        write(src, "lib.ts", "export const v = 0;\n")
        sh(src, "git", "add", "-A")
        sh(src, "git", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "v0")
        sh(self.r.root, "git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(src), "vendor/sub")
        self.r.commit("add sub")
        sh(self.r.root, "git", "tag", "b-sub")
        return self.r.root / "vendor" / "sub"

    def _move_sub(self, sub, n):
        sh(sub, "git", "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", f"move {n}")
        sh(self.r.root, "git", "add", "vendor/sub")

    def test_submodule_hashes_by_commit_and_a_later_move_is_refused(self):
        sub = self._submodule()
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        self._move_sub(sub, 1)
        a = self.r.run("--fingerprint", "--base", "b-sub").stdout.strip()
        self._move_sub(sub, 2)
        b = self.r.run("--fingerprint", "--base", "b-sub").stdout.strip()
        self.assertNotEqual(a, b, "moving a submodule's commit must change the fingerprint")
        p = self.r.run("--base", "b-sub", "--goal", "g", "--slug", "sub")
        self.assertIn(p.returncode, (0, 3), p.stderr)
        folder = next((self.r.home / NAME).glob("*-sub"))
        self.r.commit("as attacked")
        self.assertEqual(self.r.run("--fingerprint", "--base", "b-sub", "--head", "HEAD").stdout.strip(), b,
                         "a submodule hashes the same checked out and committed")
        self._move_sub(sub, 3)
        self.r.commit("moved after the attack")
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("differs from what the last round", p.stderr)

    def test_submodule_as_attacked_passes_judge(self):
        sub = self._submodule()
        self._move_sub(sub, 1)
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        self.r.run("--base", "b-sub", "--goal", "g", "--slug", "subok")
        folder = next((self.r.home / NAME).glob("*-subok"))
        self.r.commit("as attacked")
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_unreadable_path_is_refused_not_hashed(self):
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        f = self.r.root / "lib" / "secret.ts"
        write(self.r.root, "lib/secret.ts", "export const k = 1;\n")
        f.chmod(0)
        try:
            p = self.r.run("--fingerprint", "--base", "base")
            self.assertEqual(p.returncode, 2, p.stdout)
            self.assertIn("cannot read `lib/secret.ts`", p.stderr)
        finally:
            f.chmod(0o644)

    def test_paths_with_spaces_and_quotes_work_end_to_end(self):
        r = Repo(name="my app", parent="dir with space 'and quote'")
        try:
            write(r.root, "app/auth/callback.ts", "export function go(n) {\n  if (!n) return '/';\n}\n")
            p = r.run("--base", "base", "--goal", "Only same-site redirects", "--slug", "sp")
            self.assertIn(p.returncode, (0, 3), p.stderr)
            folder = next((r.home / "my app").glob("*-sp"))
            text = (folder / "brief.md").read_text()
            fp = re.search(r"Fingerprint of the change: `([0-9a-f]{64})`", text).group(1)
            fp_cmd = text.split("Before you report, run `", 1)[1].split("`. If it", 1)[0]
            q = subprocess.run(shlex.split(fp_cmd), capture_output=True, text=True, env=r.env)
            self.assertEqual(q.stdout.strip(), fp, q.stderr)
            diff_cmd = text.split("Read the diff yourself: `", 1)[1].split("`", 1)[0].split("  (and read")[0]
            q = subprocess.run(shlex.split(diff_cmd), capture_output=True, text=True, env=r.env)
            self.assertEqual(q.returncode, 0, q.stderr)
            r.commit("redir")
            p = r.run("--judge", str(folder))
            self.assertEqual(p.returncode, 0, p.stderr)
            jb = (folder / "judge-brief.md").read_text()
            head_cmd = jb.split("First run `", 1)[1].split("`", 1)[0]
            q = subprocess.run(shlex.split(head_cmd), capture_output=True, text=True, env=r.env)
            self.assertEqual(q.stdout.strip(), sh(r.root, "git", "rev-parse", "HEAD").strip(), q.stderr)
            jdiff = jb.split("The change as committed: `", 1)[1].split("`", 1)[0]
            self.assertEqual(subprocess.run(shlex.split(jdiff), capture_output=True, env=r.env).returncode, 0)
        finally:
            r.close()

    def test_judge_reads_the_commit_not_the_disk(self):
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")
        self.r.run("--base", "base", "--goal", "g", "--slug", "skip")
        folder = next((self.r.home / NAME).glob("*-skip"))
        write(self.r.root, "app/auth/callback.ts", "export const a = 2; // not what was attacked\n")
        self.r.commit("different from the attack")
        sh(self.r.root, "git", "update-index", "--skip-worktree", "app/auth/callback.ts")
        write(self.r.root, "app/auth/callback.ts", "export const a = 1;\n")  # the attacked bytes back on disk
        self.assertEqual(sh(self.r.root, "git", "status", "--porcelain"), "", "the trick hides the file from status")
        p = self.r.run("--judge", str(folder))
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("differs from what the last round", p.stderr)

    def test_base_required_outside_judge_mode(self):
        p = self.r.run("--goal", "g", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--base is required", p.stderr)

    # ---- the rest ----------------------------------------------------------------------------------------------
    def test_unknown_kind_and_bad_ref_refused(self):
        full_change(self.r)
        for kind in ("vibes", "made-up"):
            p = self.r.run("--base", "base", "--goal", "g", "--kind", kind, "--dry-run")
            self.assertEqual(p.returncode, 2, kind)
            self.assertIn("unknown kind", p.stderr)
        p = self.r.run("--base", "no-such-ref", "--goal", "g", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertIn("not a commit", p.stderr)

    def test_nothing_changed_refused(self):
        p = self.r.run("--base", "base", "--goal", "g", "--dry-run")
        self.assertEqual(p.returncode, 2)
        self.assertIn("nothing changed", p.stderr)

    def test_worktree_mode_includes_uncommitted_and_untracked(self):
        full_change(self.r)
        write(self.r.root, "README.md", "edited, not committed\n")
        write(self.r.root, "lib/new_helper.ts", "if (x) throw new Error('no');\n")
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn("`README.md` (modified)", text)
        self.assertIn("`lib/new_helper.ts` (new, untracked)", text)
        self.assertIn("lib/new_helper.ts:1", text, "untracked guard lines become mutant candidates")
        committed, _, _ = self.brief("--base", "base", "--head", "HEAD", "--goal", "g")
        self.assertNotIn("lib/new_helper.ts", committed)
        self.assertNotIn("`README.md`", committed)
        self.assertIn("(committed only)", committed)

    def test_mutants_cite_guard_lines_and_skip_comments(self):
        full_change(self.r)
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn("`app/auth/callback.ts:2`: delete or invert `if (!next.startsWith('/')) return '/';`", text)
        self.assertIn("db/migrations/0001_things.sql:4", text)
        self.assertNotRegex(text, r"M\d+\. `db/migrations/0001_things.sql:1`", "a comment line is never a mutant")
        self.assertNotIn("0001_things.sql:1`", text, "a changed comment is not a sign-in signal either")
        self.assertIn("Drop `enable row level security`", text)

    def test_mutants_only_from_code_files(self):
        write(self.r.root, "docs/NOTES.md", "if the owner leaves, raise it with the team\n")
        write(self.r.root, "lib/x.py", "if owner is None:\n    raise ValueError('no owner')\n")
        self.r.commit("notes")
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertNotIn("docs/NOTES.md:1`: delete", text)
        self.assertIn("`docs/NOTES.md` (added) [prose: the builder's words, not evidence]", text)
        self.assertIn("`lib/x.py:1`: delete or invert `if owner is None:`", text)

    def test_checks_detected_from_package_json(self):
        full_change(self.r)
        text, _, _ = self.brief("--base", "base", "--goal", "g", "--check", "npm run smoke:todos")
        for c in ("`npm run typecheck`", "`npm run lint`", "`npm run test`", "`npm run build`", "`npm run smoke:todos`"):
            self.assertIn(c, text)
        self.assertIn("2 more check scripts", text)
        self.assertIn("is the full gate", text)

    def test_read_paths_checked(self):
        full_change(self.r)
        write(self.r.root, "docs/decisions/001-x.md", "# x\n")
        self.r.commit("adr")
        text, _, _ = self.brief("--base", "base", "--goal", "g", "--read", "docs/decisions/001-x.md",
                                "--read", "docs/decisions/999-missing.md")
        self.assertIn("001-x.md`\n", text)
        self.assertIn("999-missing.md` (NOT FOUND", text)

    def test_template_fully_filled_and_sections_present(self):
        full_change(self.r)
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertNotIn("{{", text)
        for s in ("## Guards this change removed", "## Mutants to plant", "## Two phases", "## Rules", "BLOCKING",
                  "MAJOR", "MINOR", "file:line", "Failing scenario", "Send nothing to a real address", "Cleanup proof",
                  "Claims (phase 2)"):
            self.assertIn(s, text)

    def test_write_once_and_repo_untouched(self):
        full_change(self.r)
        write(self.r.root, "README.md", "dirty\n")
        git_dir = self.r.root / ".git"
        index_before = hashlib.sha256((git_dir / "index").read_bytes()).hexdigest()
        status_before = sh(self.r.root, "git", "--no-optional-locks", "status", "--porcelain")
        p = self.r.run("--base", "base", "--goal", "g", "--slug", "w")
        self.assertIn(p.returncode, (0, 3), p.stderr)
        out = next((self.r.home / NAME).glob("*-w"))
        self.assertTrue((out / "brief.md").is_file())
        self.assertTrue((out / "probes").is_dir())
        self.assertIn("NEXT: a NEW agent", p.stdout)
        p2 = self.r.run("--base", "base", "--goal", "g", "--slug", "w")
        self.assertEqual(p2.returncode, 2)
        self.assertIn("already exists", p2.stderr)
        self.assertEqual(hashlib.sha256((git_dir / "index").read_bytes()).hexdigest(), index_before)
        self.assertEqual(sh(self.r.root, "git", "--no-optional-locks", "status", "--porcelain"), status_before)

    def test_fingerprint_stable_and_moves_with_tree(self):
        full_change(self.r)
        a = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        b = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        self.assertEqual(a, b)
        self.assertEqual(len(a), 64)
        write(self.r.root, "lib/payments/client.ts", "export const price = 11;\n")
        c = self.r.run("--fingerprint", "--base", "base").stdout.strip()
        self.assertNotEqual(a, c)
        text, _, _ = self.brief("--base", "base", "--goal", "g")
        self.assertIn(c, text, "the brief carries the current fingerprint")

    def test_deleted_line_starting_with_sql_comment_does_not_confuse_parser(self):
        write(self.r.root, "db/x.sql", "-- header\nselect 1;\n")
        self.r.commit("sql")
        sh(self.r.root, "git", "tag", "base2")
        write(self.r.root, "db/x.sql", "select 2;\nif_guard();\n")
        self.r.commit("sql2")
        text, _, _ = self.brief("--base", "base2", "--goal", "g")
        self.assertIn("`db/x.sql` (modified)", text)
        self.assertNotIn("`header`", text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
