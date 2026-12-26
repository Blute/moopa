#!/usr/bin/env python3
"""Acceptance tests for scripts/verify: what it promises about edits, resets, isolation and removal.

Copies scripts/verify_test/project and this checkout into a temporary git repository, starts that worktree's
own stack and removes only what it started. Needs Docker and Python 3.12+. Run from Moopa's root:
  python3 scripts/test_verify.py
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
MOOPA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOOPA / "scripts"))
import verify_stack  # noqa: E402

SAVE = ("/notes/", "save", "--as", "writer", "--data")


def make_project(folder):
    shutil.copytree(MOOPA / "scripts/verify_test/project", folder)
    (folder / "gitignore").rename(folder / ".gitignore")
    shutil.copytree(MOOPA, folder / "code/moopa", ignore=shutil.ignore_patterns(".git", "verify_test", "__pycache__"))
    for command in (["init", "-q"], ["add", "-A"], ["-c", "user.name=Test", "-c", "user.email=test@example.com",
                                                    "commit", "-qm", "Sample"]):
        subprocess.run(["git", "-C", folder, *command], check=True)
    return folder.resolve()


def verify(project, *args, ok=True):
    result = subprocess.run([project / "code/moopa/scripts/verify", *args], cwd=project, text=True,
                            stdin=subprocess.DEVNULL, capture_output=True)
    output = result.stdout + result.stderr
    if ok is not None and (result.returncode == 0) != ok:
        raise AssertionError(f"verify {' '.join(args)} exited {result.returncode}:\n{output}")
    return output


class Rows(unittest.TestCase):
    def row(self, op, before, after, table="note", pk=("id",)):
        values = after or before
        return dict(table_name=table, op=op, pk={k: values[k] for k in pk}, old_row=before, new_row=after)

    def test_a_request_shows_as_its_net_change(self):
        a, b = {"id": 1, "x": "a"}, {"id": 1, "x": "b"}
        entries, _ = verify_stack.net_changes([
            self.row("UPDATE", a, b), self.row("UPDATE", b, {"id": 2, "x": "b"}),
            self.row("INSERT", None, {"id": 9}), self.row("DELETE", {"id": 9}, None)])
        self.assertEqual(entries, {("note", '{"id": 2}'): (a, {"id": 2, "x": "b"})})

    def test_credentials_are_not_printed(self):
        for table, column in (("moo_login_grant", "token_hash"), ("app_private_setting", "value"),
                              ("moo_profile_extended_session", "device_id"), ("moo_error_log", "session_scope")):
            self.assertEqual(verify_stack.show(table, column, "synthetic"), "[hidden]")
        self.assertEqual(verify_stack.show("note", "title", "First"), '"First"')


class Stack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.project = make_project(Path(cls.temporary.name) / "sample")
        cls.name = "moopa-verify-" + verify_stack.run_name(cls.project)
        cls.addClassCleanup(verify, cls.project, "down", ok=None)
        verify(cls.project, "up")  # The project has no code/www/logs, as in a fresh worktree.

    def setUp(self):
        verify(self.project, "reset")

    def edit(self, path, before, after):
        file = self.project / path
        original = file.read_text()
        self.assertIn(before, original)
        file.write_text(original.replace(before, after))
        self.addCleanup(file.write_text, original)

    def sql(self, query):
        lines = verify(self.project, "sql", f"COPY ({query}) TO STDOUT").strip().splitlines()
        return lines

    def test_actors_reach_their_own_apps(self):
        self.assertIn('"app":"hub"', verify(self.project, "try", "/", "--as", "writer"))
        # Secure cookies carry this session over plain HTTP to another app's localhost name.
        self.assertIn('"app":"field"', verify(self.project, "try", "/", "--as", "driver"))
        self.assertIn("HTTP 403", verify(self.project, "try", "/notes/", "load", "--as", "reader"))
        self.assertIn("Location: /login/", verify(self.project, "try", "/", "--as", "anon"))
        self.assertIn("--as", verify(self.project, "try", "/", ok=False))

    def test_an_expired_session_signs_in_again(self):
        verify(self.project, "sql", "UPDATE cf_session_data_rcfml SET expires_at = 1;"
                                    "DELETE FROM moo_profile_extended_session")
        output = verify(self.project, "try", "/", "--as", "writer")
        self.assertIn("HTTP 200", output)
        self.assertIn("db: 0 rows changed", output)

    def test_changes_refusals_and_failures_are_reported(self):
        saved = verify(self.project, "try", *SAVE, '{"title":"Third"}')
        self.assertIn("db: 1 row changed\n  + note ", saved)
        refused = verify(self.project, "try", *SAVE, '{"title":""}')
        self.assertIn("HTTP 422", refused)
        self.assertIn("X-Refusal: true", refused)
        self.assertIn("db: 0 rows changed", refused)
        first = self.sql("SELECT fixture('first')")[0]
        removed = verify(self.project, "try", "/notes/", "remove", "--as", "writer", "--data", json.dumps({"id": first}))
        self.assertIn("- note " + first, removed)
        self.assertIn("- note_comment ", removed)  # The database's own cascade
        failed = verify(self.project, "try", "/notes/", "fail", "--as", "writer", ok=False)
        self.assertRegex(failed, r"error: The sample failure\n  at /code/apps/hub/routes/notes.cfc:\d+")

    def test_edits_apply_at_once_and_survive_a_reset_without_changing_the_seed(self):
        verify(self.project, "try", *SAVE, '{"title":"Stray"}')
        self.edit("code/apps/hub/routes/notes.cfc", '<cffunction name="fail">',
                  '<cffunction name="added"><cfreturn { "added": true } /></cffunction>\n<cffunction name="fail">')
        added = ("try", "/notes/", "added", "--as", "writer")
        self.assertIn('"added":true', verify(self.project, *added))
        verify(self.project, "reset")
        self.assertEqual(self.sql("SELECT count(*) FROM moo_route_endpoint WHERE name = 'added'"), ["1"])
        self.assertIn('"added":true', verify(self.project, *added))
        self.assertEqual(self.sql("SELECT title FROM note ORDER BY 1"), ["First", "Second"])

        verify(self.project, "try", *SAVE, '{"title":"Stray"}')
        route = self.project / "code/apps/hub/routes/fresh.cfc"
        route.write_text('<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000099" open_to="logged_in">'
                         '<cffunction name="get"><cfreturn "fresh" /></cffunction></cfcomponent>')
        self.addCleanup(route.unlink)
        self.edit("code/shared/tables/note.cfc", '"body": {', '"extra": { "type": "text" }, "body": {')
        output = verify(self.project, "try", "/fresh/", "--as", "writer")
        self.assertIn("Reseeding", output)
        self.assertIn("HTTP 200", output)
        verify(self.project, "reset")
        self.assertIn("HTTP 200", verify(self.project, "try", "/fresh/", "--as", "writer"))
        self.assertEqual(self.sql("SELECT title, extra FROM note ORDER BY 1"), ["First\t\\N", "Second\t\\N"])

    def test_a_broken_edit_is_reported_until_it_is_fixed(self):
        file = self.project / "code/shared/lib/broken.cfc"
        self.addCleanup(file.unlink)
        file.write_text('<cfcomponent><cffunction name="init"><cfthrow message="Broken on purpose" /></cffunction></cfcomponent>')
        for _ in range(2):
            self.assertIn("Broken on purpose", verify(self.project, "try", "/", "--as", "writer", ok=False))
        file.write_text('<cfcomponent><cffunction name="init"><cfreturn this /></cffunction></cfcomponent>')
        self.assertIn("HTTP 200", verify(self.project, "try", "/", "--as", "writer"))

    def test_parallel_requests_take_turns(self):
        self.edit("code/apps/hub/routes/notes.cfc", '"Enter a title."', '"Enter one."')
        titles = [f"Parallel {n}" for n in range(4)]
        with ThreadPoolExecutor(4) as pool:
            outputs = list(pool.map(lambda t: verify(self.project, "try", *SAVE, json.dumps({"title": t})), titles))
        for title, output in zip(titles, outputs):
            self.assertIn("HTTP 200", output)
            self.assertIn("db: 1 row changed", output)
            self.assertIn(f'title: "{title}"', output)

    def test_schema_comparison_ignores_the_journal(self):
        attached = "SELECT count(*) > 0 FROM pg_trigger WHERE tgname LIKE 'moopa_verify%'"
        self.assertEqual(self.sql(attached), ["t"])
        verify(self.project, "init")  # Fails unless ?deploy answers NOTHING TO DEPLOY.
        verify(self.project, "sql", "ALTER TABLE note ADD COLUMN stray text")
        output = verify(self.project, "init", ok=False)
        self.assertIn("stray", output)
        self.assertNotIn("moopa_verify", output)

    def test_only_the_gateway_is_reachable(self):
        for key in ("hub", "db"):
            found = json.loads(verify_stack.docker("inspect", f"{self.name}-{key}"))[0]
            self.assertEqual(list(found["NetworkSettings"]["Networks"]), [self.name])
            self.assertFalse(found["HostConfig"]["PortBindings"])
        ports = json.loads(verify_stack.docker("inspect", self.name + "-gateway"))[0]["HostConfig"]["PortBindings"]
        self.assertEqual({binding["HostIp"] for bindings in ports.values() for binding in bindings}, {"127.0.0.1"})
        outside = subprocess.run(["docker", "exec", self.name + "-hub", "curl", "-sS", "-m", "3", "http://1.1.1.1"],
                                 capture_output=True)
        self.assertNotEqual(outside.returncode, 0)

    @unittest.skipUnless(shutil.which("agent-browser"), "agent-browser isn't installed")
    def test_a_page_is_checked_in_a_browser(self):
        faulty = verify(self.project, "look", "/faulty/", "--as", "writer", "--width", "390", ok=False)
        for expected in ("console: Sample console error", "page error: Error: Sample page error",
                         "HTTP 404: GET http://hub.localhost", "scrolls sideways: ", "div#wide",
                         "Not loaded from outside the stack: assets.invalid"):
            self.assertIn(expected, faulty)
        self.assertNotIn("HTTP 404: GET https://assets.invalid", faulty)
        # One page's faults aren't reported for the next. A reset doesn't sign the browser out, even from a
        # session made after the seed.
        (verify_stack.ROOT / verify_stack.run_name(self.project) / "cookies/writer@hub").unlink()
        self.assertIn('"writer@example.com"', verify(self.project, "look", "/plain/", "--as", "writer"))
        verify(self.project, "reset")
        session = f"{self.name}-hub-writer"
        for step in (["reload"], ["get", "title"]):
            page = subprocess.run(["agent-browser", "--session", session, *step], capture_output=True, text=True)
        self.assertIn("writer@example.com", page.stdout)
        self.assertIn("/login/", verify(self.project, "look", "/plain/", "--as", "anon", "--close", ok=None))

    def test_unsafe_places_are_refused(self):
        secret = self.project / "code/shared/.env"
        secret.touch()
        self.addCleanup(secret.unlink)
        self.assertIn("Refusing to mount code/shared/.env", verify(self.project, "try", "/", "--as", "anon", ok=False))
        for name, value in (("DOCKER_HOST", "tcp://192.0.2.1:2375"), ("APP_ENVIRONMENT", "production")):
            result = subprocess.run([self.project / "code/moopa/scripts/verify", "up"], cwd=self.project,
                                    env=os.environ | {name: value}, capture_output=True)
            self.assertEqual(result.returncode, 1)

    def test_a_projects_own_database_image_is_never_fetched(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = make_project(Path(temporary) / "private")
            settings = project / "config/verification.json"
            settings.write_text(json.dumps(json.loads(settings.read_text()) |
                                           {"database_image": "registry.invalid/private:18"}))
            output = verify(project, "up", ok=False)
            self.assertIn("There is no image registry.invalid/private:18 on this machine", output)
            self.assertNotIn("Fetching", output)


class Removal(unittest.TestCase):
    def test_a_stack_with_something_else_attached_is_left_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = make_project(Path(temporary) / "gone")
            stack = verify_stack.Stack(verify_stack.run_name(project), project)
            adapter = stack.name + "-web"
            self.addCleanup(lambda: verify_stack.quiet(stack.remove))
            self.addCleanup(lambda: verify_stack.quiet(verify_stack.docker, "rm", "-f", adapter))
            verify(project, "up", "--empty")
            # A preview adapter carries the run's label too, and must not be taken for part of the stack.
            verify_stack.docker("run", "-d", "--name", adapter, "--network", stack.name, "--label",
                                f"{verify_stack.LABEL}={stack.name}", verify_stack.GATEWAY_IMAGE)
            elsewhere = make_project(Path(temporary) / "elsewhere")
            shutil.rmtree(project)
            self.assertRegex(verify(elsewhere, "list"), stack.name + ".*STALE")
            self.assertIn("Refusing to remove " + stack.name, verify(elsewhere, "down", "--stale", ok=False))
            self.assertIn(adapter, verify(elsewhere, "down", stack.name, "--yes", ok=False))
            self.assertRegex(verify(elsewhere, "list"), stack.name + "  4/4 running")
            verify_stack.docker("rm", "-f", adapter)
            self.assertIn("Would remove " + stack.name, verify(elsewhere, "down", stack.name))
            verify(elsewhere, "down", stack.name, "--yes")
            self.assertNotIn(stack.name, verify(elsewhere, "list"))


if __name__ == "__main__":
    verify_stack.check_machine()
    unittest.main()
