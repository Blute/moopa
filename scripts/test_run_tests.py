#!/usr/bin/env python3
"""Acceptance tests for scripts/test: what it promises about failures, separate files, --changed and cleaning up.

Copies scripts/verify_test/project and this checkout into a temporary git repository and runs small tests there.
Needs Docker, Node and Python 3.12+. Run from Moopa's root:
  python3 scripts/test_run_tests.py
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests  # noqa: E402
from test_verify import make_project  # noqa: E402


def script(body):
    return f"<cfscript>\n{body}\n</cfscript>\n"


def leftovers(project):
    return [subprocess.run(["docker", kind, "ls", *more, "-q", "--filter", f"label={run_tests.LABEL}.worktree={project}"],
                           capture_output=True, text=True, check=True).stdout.split()
            for kind, more in (("container", ["-a"]), ("network", []))]


class Choosing(unittest.TestCase):
    def test_a_change_nobody_placed_runs_everything(self):
        features = {"orders": ["orders/a.server.cfm"], "notes": ["notes/a.server.cfm"]}
        links = {"orders": [run_tests.pattern("code/apps/hub/routes/orders/**")], "notes": [run_tests.pattern("code/*/lib/note?.cfc")]}
        nothing = [run_tests.pattern("*.md"), run_tests.pattern("docs/**")]
        for paths, expected in (
                (["code/apps/hub/routes/orders/[id]/index.cfc"], {"orders"}), (["code/shared/lib/notes.cfc", "docs/a/b.md"], {"notes"}),
                (["tests/orders/a.server.cfm"], {"orders"}), (["README.md"], set()), ([], set()),
                (["code/shared/lib/other.cfc", "README.md"], set(features)), (["code/README.md"], set(features)),
                (["tests/shared/server.cfm"], set(features)), (["tests/gone/a.server.cfm"], set(features)), (None, set(features))):
            with self.subTest(paths):
                found, why = run_tests.affected(paths, features, links, nothing)
                self.assertEqual(found, expected)
                self.assertEqual(bool(why), expected == set(features))

    def test_the_engine_image_is_the_one_the_dockerfile_builds_on(self):
        with tempfile.TemporaryDirectory() as folder:
            for text, image in (("ARG E=engine:1\nFROM ${E}\n", "engine:1"), ("FROM --platform=linux/amd64 a:1 AS base\nFROM node:24 AS js\nFROM base\n", "a:1")):
                (Path(folder) / "Dockerfile").write_text(text)
                self.assertEqual(run_tests.engine_image(Path(folder)), image)


class Runs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(dir=Path.home() / ".cache", prefix="moopa-test-sample-")
        cls.addClassCleanup(cls.folder.cleanup)
        cls.project = make_project(Path(cls.folder.name) / "sample")

    def setUp(self):
        self.addCleanup(subprocess.run, ["git", "-C", self.project, "clean", "-fdq", "tests"], check=True)

    def put(self, path, text):
        path = self.project / "tests" / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run_tests(self, *args, code=0):
        result = subprocess.run([self.project / "code/moopa/scripts/test", *args], cwd=self.project, text=True,
                                stdin=subprocess.DEVNULL, capture_output=True)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, output)
        return output

    def test_each_file_has_its_own_rows_names_and_helpers(self):
        self.put("shared/server.cfm", script("function titled(required string title) { return one(\"INSERT INTO note (title) VALUES (?) RETURNING id::text AS id\", [title]).id; }"))
        for name in "abcd":
            self.put(f"notes/{name}.server.cfm", script(
                f"title = \"{name}\"; titled(title);\nfunction mine() {{ return title; }}\n"
                f"expectEqual(\"its own variable\", mine(), \"{name}\");\n"
                "expectEqual(\"its own row alone\", count(\"SELECT count(*) FROM note\"), 1);"))
        self.put("notes/words.script.mjs", "import test from 'node:test';\nimport assert from 'node:assert/strict';\n"
                 "test('adds', () => assert.equal(1 + 1, 2));\ntest('has no settings', () => assert.equal(process.env.SECRET_SETTING, undefined));\n")
        os.environ["SECRET_SETTING"] = "x"
        self.addCleanup(os.environ.pop, "SECRET_SETTING")
        output = self.run_tests("--all", "--random", "7")
        self.assertRegex(output, "PASSED: 5 files, 10 checks")
        self.assertRegex(self.run_tests("notes/a.server.cfm"), "PASSED: 1 file, 2 checks")

    def test_every_way_to_fail_is_a_failure_that_says_why(self):
        self.put("bad/wrong.server.cfm", script("expectEqual(\"three notes\", count(\"SELECT count(*) FROM note\"), 3);\n"
                 "expectRefusal(\"refused\", \"no room\", function() { throw(message = \"another reason\"); });\n"
                 "expectRefusal(\"refused at all\", \"no room\", function() {});\ncheck(\"passes\", true);"))
        self.put("bad/crash.server.cfm", script("check(\"first\", true);\nnothingLikeThis();"))
        self.put("bad/stops.server.cfm", script("check(\"first\", true);\nabort;"))
        self.put("bad/empty.server.cfm", script("a = 1;"))
        self.put("bad/hangs.server.cfm", script("check(\"first\", true);\nsleep(60000);"))
        self.put("bad/race.server.cfm", script("expectEqual(\"both ran\", together(2, function(n) { if (n == 2) throw(message = \"lost\"); return n; }), [1, 2]);"))
        self.put("bad/wrong.script.mjs", "import test from 'node:test';\nimport assert from 'node:assert/strict';\ntest('sum', () => assert.equal(1, 2));\n")
        self.put("bad/empty.script.mjs", "export const a = 1;\n")
        self.put("bad/skips.script.mjs", "import test from 'node:test';\ntest.skip('later', () => {});\n")
        output = self.run_tests("bad", "--timeout", "8", code=1)
        for words in ("three notes  (line 2)\n    expected: 3\n    found:    0",
                      "expected: refused, saying: no room\n    found:    another reason", "found:    it was not refused",
                      "tests/bad/crash.server.cfm:3", "stopped before the file reached its end", "It has no checks.",
                      "Still running after 8 seconds", 'found:    [1, {"error": "lost "}]', "It has no tests.", "did not run (skipped",
                      "FAILED: 9 files"):
            self.assertIn(words, output)
        self.assertNotIn("  - passes", output)

    def test_an_endpoint_is_called_as_a_page_calls_it(self):
        person = ("person = one(\"INSERT INTO moo_profile (full_name, email, app_name, can_login) VALUES ('Test', 'a@example.com', 'hub', true) RETURNING id::text AS id\").id;\n")
        self.put("notes/a.server.cfm", script(person + """
            request.mark = "mine"; url.mark = "mine"; session.auth = { "mark": "mine" };
            queryExecute("INSERT INTO moo_login_log (status) VALUES ('Login')");
            id = callEndpoint("/notes/", "save", person, { "title": "One" }).id;
            expectEqual("a list is what the page reads", callEndpoint("/notes/", "load", person).records.map(function(r) { return r.title; }), ["One"]);
            expectRefusal("a refusal has its message", "Enter a title", function() { callEndpoint("/notes/", "save", person); });
            expectEqual("the refusal before isn't this answer's", callEndpoint("/notes/?q=a%20b%3Dc&id=#id#", "echo", person),
                { "url": { "route": "/notes/", "q": "a b=c", "id": id }, "data": {}, "mark": "none", "email": "a@example.com" });
            expectEqual("nobody is signed in", callEndpoint("/notes/", "echo", "", { "a": 1 }).email, "nobody");
            expectEqual("the file's own scopes are back", [request, url, session.auth], [{ "mark": "mine" }, { "mark": "mine" }, { "mark": "mine" }]);
            expectEqual("who may use it", [mayUse("/notes/", "load", person), mayUse("/notes/", "load", ""), mayUse("/notes/", "load", person, true), mayUse("/plain/", "get", person)], [false, false, true, true]);
            expectEqual("no call is a sign-in", count("SELECT count(*) FROM moo_login_log"), 1);
            both = together(2, function(n) { return callEndpoint("/notes/", "slow", person); });
            expectEqual("two at once would share a request", both.filter(function(r) { return findNoCase("One endpoint at a time", r.error ?: ""); }).len(), 1);"""))
        self.assertRegex(self.run_tests("notes"), "PASSED: 1 file, 8 checks")
        # An error isn't a refusal, whatever its words.
        self.put("notes/a.server.cfm", script(person + 'expectRefusal("refused", "sample failure", function() { callEndpoint("/notes/", "fail", person); });'))
        self.put("notes/b.server.cfm", script(person + 'refusal(function() { callEndpoint("/notes/", "nope", person); });'))
        output = self.run_tests("notes", code=1)
        self.assertRegex(output, r"fail of /notes/ failed: The sample failure +\(\S*routes/notes\.cfc:\d+\)")
        self.assertIn("Hub has no endpoint nope at /notes/", output)

    def test_no_test_is_a_failure_and_a_misnamed_one_is_found(self):
        self.assertIn("No tests found", self.run_tests("--all", code=1))
        self.assertIn("No tests found for orders", self.run_tests("orders", code=1))
        self.put("notes/a.script.mjs", "")
        self.put("notes/b.cfm", "")
        self.assertIn("tests/notes/b.cfm would never run", self.run_tests("notes", code=1))
        (self.project / "tests/notes/a.script.mjs").unlink()
        self.assertIn("tests/notes/b.cfm would never run", self.run_tests("--all", code=1))
        self.put("orders/a.script.mjs", "import test from 'node:test';\ntest('a', () => {});\n")
        self.put("features.json", json.dumps({"other_folders": ["notes"]}))
        self.assertIn("Not run by this command: tests/notes", self.run_tests("--all"))
        self.assertIn("Random order 0", self.run_tests("orders", "--random", "0"))
        self.put("lost.server.cfm", "")
        self.assertIn("tests/lost.server.cfm would never run", self.run_tests("orders", code=1))

    def test_what_a_script_starts_ends_with_it(self):
        self.put("slow/a.script.mjs", "import { spawn } from 'node:child_process';\nimport { writeFileSync } from 'node:fs';\n"
                 "const child = spawn('sleep', ['300'], { stdio: 'inherit' });\nwriteFileSync('tests/slow/pid', String(child.pid));\n")
        began = time.monotonic()
        self.assertIn("Still running after 2 seconds", self.run_tests("slow", "--timeout", "2", code=1))
        self.assertLess(time.monotonic() - began, 10)
        time.sleep(.3)
        self.assertFalse(Path("/proc", (self.project / "tests/slow/pid").read_text()).exists())

    def test_changed_runs_what_the_branch_affects(self):
        passing = "import test from 'node:test';\ntest('a', () => {});\n"
        self.put("notes/a.script.mjs", passing)
        self.put("orders/a.script.mjs", passing)
        self.put("features.json", json.dumps({"features": {"notes": ["code/apps/hub/routes/notes.cfc"]}, "affects_nothing": ["*.md", "tests/features.json"]}))
        git = ["git", "-C", self.project, "-c", "user.name=Test", "-c", "user.email=test@example.com"]
        start = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        self.addCleanup(subprocess.run, [*git, "reset", "-q", "--hard", start], check=True)
        self.assertIn("Git can't say what changed", self.run_tests("--changed", "--list"))
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "Tests"], check=True)
        self.assertIn("Nothing that changed", self.run_tests("--changed", "--base", "HEAD"))
        route = self.project / "code/apps/hub/routes/notes.cfc"
        route.write_text(route.read_text() + "\n")
        self.assertEqual(self.run_tests("--changed", "--base", "HEAD", "--list"), "Affected: notes\nnotes/a.script.mjs\n")
        (self.project / "code/shared/lib/new.cfc").write_text("")
        self.addCleanup((self.project / "code/shared/lib/new.cfc").unlink, missing_ok=True)
        self.assertIn("orders/a.script.mjs", self.run_tests("--changed", "--base", "HEAD", "--list"))

    def test_a_changed_table_is_in_the_next_run(self):
        self.put("notes/a.server.cfm", script("expectEqual(\"columns\", count(\"SELECT count(*) FROM information_schema.columns WHERE table_name = 'note' AND column_name = 'colour'\"), 1);"))
        self.run_tests("notes", code=1)
        table = self.project / "code/shared/tables/note.cfc"
        text = table.read_text()
        self.addCleanup(table.write_text, text)
        # The comment makes it a schema no earlier run has saved.
        table.write_text(text.replace('"body": {', '"colour": { "type": "text" }, "body": {') + f"<!--- {os.urandom(8).hex()} --->")
        folder = Path.home() / ".cache/moopa-tests/schemas"  # Every project's.
        others = set(folder.glob("*.tar"))
        self.assertIn("new schema", self.run_tests("notes"))
        saved = set(folder.glob("*.tar")) - others
        self.assertIn("saved schema", self.run_tests("notes"))
        # A saved server that no longer starts is made again.
        self.assertEqual(len(saved), 1, "Another project saved its schema at the same moment. Run this again.")
        saved = saved.pop()
        self.addCleanup(saved.unlink, missing_ok=True)
        os.truncate(saved, 100_000)
        self.assertIn("new schema", self.run_tests("notes"))
        # What a definition calls isn't in the key, so the saved schema is compared with the definitions as well.
        Path(self.project / "code/shared/lib/words.cfc").write_text('<cfcomponent><cffunction name="init"><cfreturn this /></cffunction></cfcomponent>')
        self.addCleanup((self.project / "code/shared/lib/words.cfc").unlink)
        table.write_text(text.replace('"body": {', '"#fileExists("/var/www/code/shared/lib/hue.txt") ? "colour" : "shade"#": { "type": "text" }, "body": {'))
        self.run_tests("notes", code=1)
        hue = self.project / "code/shared/lib/hue.txt"
        hue.write_text("")
        self.addCleanup(hue.unlink)
        self.assertIn("saved schema is out of date", self.run_tests("notes"))

    def test_an_environment_file_is_never_mounted(self):
        self.put("notes/a.server.cfm", script("check(\"a\", true);"))
        self.put("notes/.env", "A=1")
        self.assertIn("Refusing to mount tests/notes/.env", self.run_tests("notes", code=1))

    def test_nothing_is_left_after_an_interrupt_or_by_the_run_after_a_crash(self):
        self.put("notes/a.server.cfm", script("check(\"a\", true);\nsleep(30000);"))
        for stop, left in ((signal.SIGINT, False), (signal.SIGTERM, False), (signal.SIGKILL, True)):
            process = subprocess.Popen([self.project / "code/moopa/scripts/test", "notes"], cwd=self.project,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            until = time.monotonic() + 30
            while len(leftovers(self.project)[0]) < 2 and time.monotonic() < until:
                time.sleep(.1)
            process.send_signal(stop)
            process.wait(20)
            self.assertEqual(leftovers(self.project) != [[], []], left, stop)
        # Any later run clears it, even one that needs no database.
        self.put("words/a.script.mjs", "import test from 'node:test';\ntest('a', () => {});\n")
        self.run_tests("words")
        self.assertEqual(leftovers(self.project), [[], []])


if __name__ == "__main__":
    unittest.main()
