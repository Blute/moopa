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
import re
import shlex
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
        self.assertEqual(verify_stack.describe_changes([
            self.row("UPDATE", a, b), self.row("UPDATE", b, {"id": 2, "x": "b"}),
            self.row("INSERT", None, {"id": 9}), self.row("DELETE", {"id": 9}, None)]),
            'db: 1 row changed\n  ~ note 2 {id: 1 -> 2, x: "a" -> "b"}')
        self.assertEqual(verify_stack.describe_changes([
            self.row("DELETE", a, None), self.row("INSERT", None, b)]), 'db: 1 row changed\n  ~ note 1 {x: "a" -> "b"}')

    def test_what_a_net_change_cannot_say_is_not_guessed(self):
        twice = [self.row("INSERT", None, {"x": "a"}, pk=())] * 2
        self.assertIn("db: 2 rows changed", verify_stack.describe_changes(twice))
        self.assertIn("db: 1 row changed", verify_stack.describe_changes(
            twice + [self.row("DELETE", {"x": "a"}, None, pk=())]))
        deleted = self.row("DELETE", {"x": "a"}, None, pk=())
        self.assertEqual(verify_stack.describe_changes([deleted, deleted, *twice]).count("written, no net change"), 2)
        self.assertIn("db: 1 row changed", verify_stack.describe_changes([
            self.row("DELETE", {"id": 1}, None), self.row("INSERT", None, {"id": 2}),
            self.row("UPDATE", {"id": 2}, {"id": 1})]))
        truncate = dict(table_name="note", op="TRUNCATE", pk=None, old_row=None, new_row=None)
        output = verify_stack.describe_changes([self.row("INSERT", None, {"id": 1}), truncate,
                                                self.row("INSERT", None, {"id": 2})])
        self.assertRegex(output, r"db: 1 row changed\n  truncated note.*\n  \+ note 2$")
        broken = [self.row("UPDATE", {"id": 1, "x": "b"}, {"id": 1, "x": "c"}),
                  self.row("UPDATE", {"id": 1, "x": "a"}, {"id": 1, "x": "b"})]
        self.assertRegex(verify_stack.describe_changes(broken), "db: 0 rows changed\n  unclear note: 2 writes")

    def test_credentials_are_not_printed(self):
        secret = "synthetic-sentinel-0123456789"
        rows = [self.row("INSERT", None, {"device_id": secret, "x": "kept"}, pk=("device_id",)),
                self.row("INSERT", None, {"id": 1, "note": f"/a/?Deploy={secret}", "data": {"apiKey": [secret]},
                                          "session_scope": secret}),
                self.row("DELETE", {"token_hash": secret}, None, pk=()),
                self.row("INSERT", None, {"id": 1, "value": secret}, table="app_private_setting")]
        output = verify_stack.describe_changes(rows)
        self.assertNotIn(secret, output)
        self.assertIn('x: "kept"', output)
        for text in (f'{{"password":"{secret}"}}', f'{{\\"accessToken\\":\\"{secret}\\"}}', f"Cookie: CFID={secret}",
                     f"postgres://someone:{secret}@db/x", f'<input value="{secret}" name="csrf_token">'):
            self.assertNotIn(secret, verify_stack.hide_credentials(text))
        self.assertEqual(verify_stack.hide_credentials("Unexpected token: }"), "Unexpected token: }")


class Context(unittest.TestCase):
    def test_a_request_without_an_answer_is_not_passed_over(self):
        stack = verify_stack.Stack("sample", "/")
        stack.settings, stack.state = {"apps": ["hub"]}, {"port": 5000}
        problems, outside = stack.failed_requests([dict(
            method="GET", url=url, status=status, requestId=url[-6:]) for url, status in (
            ("http://hub.localhost:5000/a", None), ("http://hub.localhost:5000/a", 200), ("http://hub.localhost:5000/b", None), ("data:,", None),
            ("https://hub.localhost:5000/c", None), ("http://hub.localhost/d", 200), ("http://fonts.example.com/e", None))])
        self.assertEqual([problem.split()[0:2] + problem.split("/")[-1:] for problem in problems],
                         [["no", "answer:", "b"], ["wrong", "address,", "c"], ["wrong", "address,", "d"]])
        self.assertEqual(outside, {"fonts.example.com"})

    def test_an_environment_file_is_never_sent_to_a_build(self):
        def refused(files):
            with tempfile.TemporaryDirectory() as folder:
                for name, text in files.items():
                    (Path(folder) / name).parent.mkdir(parents=True, exist_ok=True)
                    (Path(folder) / name).write_text(text)
                try:
                    verify_stack.check_context(Path(folder))
                except verify_stack.Problem:
                    return True
                return False

        root, nested, example = {".env": ""}, {"docker/dev/.env.local": ""}, {".env.example": ""}
        self.assertFalse(refused(example))
        self.assertTrue(refused({".git/local.env": ""}))
        for rules, files, expected in (("", root, True), (".env", root, False), (".env*", nested, True),
                                       ("**/.env*", nested, False), ("**/.env*\n!docker/dev", nested, True),
                                       ("docker", nested, False)):
            self.assertEqual(refused(files | {".dockerignore": rules}), expected, (rules, files))
        # A Dockerfile's own ignore file is used instead of the usual one, not as well.
        self.assertTrue(refused(root | {".dockerignore": ".env", "Dockerfile.dockerignore": "docs"}))
        self.assertFalse(refused(root | {".dockerignore": "", "Dockerfile.dockerignore": ".env"}))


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

    def test_a_signed_out_actor_fails_the_check(self):
        verify(self.project, "try", "/login/logout/", "--as", "writer")
        self.assertIn("NOT CHECKED as writer", verify(self.project, "try", "/", "--as", "writer", ok=False))
        verify(self.project, "reset")
        self.assertIn("HTTP 200", verify(self.project, "try", "/", "--as", "writer"))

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
        self.assertIn("GET /notes/, endpoint save", verify(self.project, "try", "/notes/", "save", "--as", "writer"))
        self.assertIn("POST /notes/, endpoint save", refused)
        failed = verify(self.project, "try", "/notes/", "fail", "--as", "writer", ok=False)
        self.assertRegex(failed, r"error: The sample failure\n  at /code/apps/hub/routes/notes.cfc:\d+")

    def test_credentials_in_answers_and_errors_are_hidden(self):
        secret = "synthetic-sentinel-0123456789"
        self.edit("code/apps/hub/routes/notes.cfc", "The sample failure", f"Refused password={secret}")
        self.edit("code/apps/hub/routes/notes.cfc", '{ "removed": true }', f'{{ "removed": {{ "apiKey": "{secret}" }} }}')
        failed = verify(self.project, "try", "/notes/", "fail", "--as", "writer", ok=False)
        self.assertIn("error: Refused password=[hidden]", failed)
        first = json.dumps({"id": self.sql("SELECT fixture('first')")[0]})
        answered = verify(self.project, "try", "/notes/", "remove", "--as", "writer", "--data", first)
        self.assertIn('{"removed":{"apiKey":"[hidden]"}}', answered.replace("APIKEY", "apiKey"))
        self.assertNotIn(secret, failed + answered)

    def test_a_projects_own_trigger_does_not_upset_the_journal(self):
        verify(self.project, "sql", """CREATE FUNCTION audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
            IF NEW.body = 'one' THEN UPDATE note SET body = 'two' WHERE id = NEW.id; END IF; RETURN NULL; END $$;
            CREATE TRIGGER audit AFTER INSERT OR UPDATE ON note FOR EACH ROW EXECUTE FUNCTION audit()""")
        saved = verify(self.project, "try", *SAVE, '{"title":"Third","body":"one"}')
        self.assertRegex(saved, r'db: 1 row changed\n  \+ note .*body: "two"')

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

    def test_a_new_route_alone_reseeds_and_survives_a_reset(self):
        verify(self.project, "try", *SAVE, '{"title":"Stray"}')
        route = self.project / "code/apps/hub/routes/fresh.cfc"
        route.write_text('<cfcomponent key="0d0fd44c-6c5e-4a0e-a1fb-000000000099" open_to="logged_in">'
                         '<cffunction name="get"><cfreturn "fresh" /></cffunction></cfcomponent>')
        self.addCleanup(route.unlink)
        output = verify(self.project, "try", "/fresh/", "--as", "writer")
        self.assertIn("database: routes added or removed: code/apps/hub/routes/fresh.cfc\n", output)
        self.assertIn("HTTP 200", output)
        verify(self.project, "reset")
        self.assertIn("HTTP 200", verify(self.project, "try", "/fresh/", "--as", "writer"))
        self.assertEqual(self.sql("SELECT title FROM note ORDER BY 1"), ["First", "Second"])

    def test_a_table_edit_alone_reseeds(self):
        verify(self.project, "try", *SAVE, '{"title":"Stray"}')
        self.edit("code/shared/tables/note.cfc", '"body": {', '"extra": { "type": "text" }, "body": {')
        output = verify(self.project, "try", "/", "--as", "writer")
        self.assertIn("database: table definitions: code/shared/tables/note.cfc\n", output)
        self.assertIn("HTTP 200", output)
        self.assertEqual(self.sql("SELECT title, extra FROM note ORDER BY 1"), ["First\t\\N", "Second\t\\N"])

    def test_a_broken_edit_is_reported_until_it_is_fixed(self):
        file = self.project / "code/shared/lib/broken.cfc"
        self.addCleanup(file.unlink)
        file.write_text('<cfcomponent><cffunction name="init"><cfthrow message="Broken on purpose" /></cffunction></cfcomponent>')
        for _ in range(2):
            self.assertIn("Broken on purpose", verify(self.project, "try", "/", "--as", "writer", ok=False))
        file.write_text('<cfcomponent><cffunction name="init"><cfreturn this /></cffunction></cfcomponent>')
        self.assertIn("HTTP 200", verify(self.project, "try", "/", "--as", "writer"))

    def test_an_edit_taken_back_after_reaching_only_some_apps_is_undone_in_all(self):
        file = self.project / "code/shared/lib/partly.cfc"
        file.write_text('<cfcomponent><cffunction name="init"><cfif cgi.http_host CONTAINS "field">'
                        '<cfthrow message="Not in field" /></cfif><cfreturn this /></cffunction></cfcomponent>')
        try:
            self.assertIn("Not in field", verify(self.project, "try", "/", "--as", "writer", ok=False))
        finally:
            file.unlink()
        self.assertIn("Re-initialised hub, field", verify(self.project, "try", "/", "--as", "writer"))
        self.assertNotIn("Re-initialised", verify(self.project, "try", "/", "--as", "writer"))

    def test_changed_apps_need_up(self):
        self.edit("config/verification.json", '"apps": ["hub", "field"]', '"apps": ["field", "hub"]')
        for command in (["reseed"], ["try", "/", "--as", "anon"]):
            self.assertIn("Run verify up", verify(self.project, *command, ok=False))
        self.assertEqual(self.sql("SELECT count(*) FROM note"), ["2"])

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
        attached = "SELECT count(*) > 0 FROM pg_trigger WHERE tgname LIKE '%moopa_verify%'"
        self.assertEqual(self.sql(attached), ["t"])
        verify(self.project, "init")  # Fails unless ?deploy answers NOTHING TO DEPLOY.
        verify(self.project, "sql", "ALTER TABLE note ADD COLUMN stray text")
        output = verify(self.project, "init", ok=False)
        self.assertIn("stray", output)
        self.assertNotIn("moopa_verify", output)
        # The apps still have to be re-initialised, which can only work once the seed is back.
        self.assertIn("HTTP 200", verify(self.project, "try", "/", "--as", "writer", "--reset"))
        verify(self.project, "sql", "ALTER TABLE note ADD COLUMN stray text")
        verify(self.project, "init", ok=False)
        verify(self.project, "reset")
        self.assertIn("HTTP 200", verify(self.project, "try", "/", "--as", "writer"))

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
    def test_current_preserves_the_open_dialog_and_original_viewport(self):
        first = verify(self.project, "look", "/plain/", "--as", "reader", "--width", "320")
        browser = shlex.split(re.search("Still open: (.*) snapshot -i", first)[1])
        self.assertIn("overview (", first)
        subprocess.run([*browser, "click", "button"], check=True, capture_output=True)
        subprocess.run([*browser, "fill", "dialog input", "edited"], check=True, capture_output=True)
        current = verify(self.project, "look", "--current", "--as", "reader")
        self.assertIn("at 320px", current)
        self.assertNotIn("overview (", current)
        result = subprocess.check_output([*browser, "eval",
            "JSON.stringify([innerHeight,document.querySelector('dialog[open] input').value])"], text=True)
        self.assertEqual(json.loads(json.loads(result)), [844, "edited"])
        shots = [Path(re.search(r"screenshot: (.*)", report)[1]) for report in (first, current)]
        self.assertNotEqual(*shots)
        self.assertTrue(all(path.is_file() and path.stat().st_mode & 0o777 == 0o600 for path in shots))
        verify(self.project, "look", "--current", "--as", "reader", "--close")
        self.assertIn("INCONCLUSIVE", verify(self.project, "look", "--current", "--as", "reader", ok=False))

    @unittest.skipUnless(shutil.which("agent-browser"), "agent-browser isn't installed")
    def test_a_page_is_checked_in_a_browser(self):
        faulty = verify(self.project, "look", "/faulty/", "--as", "writer", "--width", "390", ok=False)
        for expected in ("console: Sample console error", "page error: Error: Sample page error",
                         "HTTP 404: GET http://hub.localhost", "of main.moo-shell-content, from div#wide\n",
                         "wrong address, not one of this stack's apps: GET http://hub.localhost:59999/b.png",
                         "UNVERIFIED (assets)", "Not loaded from outside the stack: assets.invalid"):
            self.assertIn(expected, faulty)
        self.assertIn("no console errors", verify(self.project, "look", "/plain/", "--as", "writer", "--width", "390"))
        self.assertIn('/login/ "Sign in', verify(self.project, "look", "/plain/", "--as", "anon", "--close"))
        self.assertIn("INCONCLUSIVE: the page was still loading",
                      verify(self.project, "look", "/busy/", "--as", "writer", ok=False))
        verify(self.project, "try", "/login/logout/", "--as", "writer")
        self.assertIn("INCONCLUSIVE: the app asked writer to sign in",
                      verify(self.project, "look", "/plain/", "--as", "writer", "--close", ok=False))

    @unittest.skipUnless(shutil.which("agent-browser"), "agent-browser isn't installed")
    def test_a_reset_keeps_a_browser_signed_in_from_an_unchanged_seed(self):
        def seed():
            verify_stack.docker("exec", self.name + "-db", "psql", "-U", "postgres", "-c",
                                "ALTER DATABASE seed ALLOW_CONNECTIONS true")
            try:
                return verify_stack.docker("exec", self.name + "-db", "pg_dump", "-U", "postgres", "--restrict-key=x", "seed")
            finally:
                verify_stack.docker("exec", self.name + "-db", "psql", "-U", "postgres", "-c",
                                    "ALTER DATABASE seed ALLOW_CONNECTIONS false")

        before = seed()
        # A session made after the seed, while its actor held a role they don't have in it.
        (verify_stack.ROOT / verify_stack.run_name(self.project) / "cookies/reader@hub").unlink()
        verify(self.project, "sql", "INSERT INTO moo_profile_roles(primary_id, foreign_id) "
                                    "VALUES (fixture('reader'), fixture('writers'))")
        output = verify(self.project, "look", "/plain/", "--as", "reader")
        self.assertIn("reader@example.com", output)
        browser = shlex.split(re.search("Still open: (.*) snapshot -i", output)[1])  # As an agent goes on with it
        self.assertIn("HTTP 200", verify(self.project, "try", "/notes/", "load", "--as", "reader"))
        verify(self.project, "reset")
        # Moopa looks for a session's device again after a minute.
        verify(self.project, "sql", """UPDATE cf_session_data_rcfml SET data = regexp_replace(
            data, '("device_checked_at":[^}]*"secs":)[0-9]+', '\\1 1')""")
        script = """(async () => [(await fetch('/plain/')).url, (await (await fetch('/plain/')).text()).includes('reader@'),
            (await fetch('/notes/?X-Endpoint=load', { headers: { 'X-Fetch-Request': 'true' } })).status].join(' '))()"""
        page = subprocess.run([*browser, "eval", script], capture_output=True, text=True)
        self.assertRegex(page.stdout, "/plain/ true 403")
        # Nor does going on with it reach another port on this machine: the stack's gateway answers instead.
        page = subprocess.run([*browser, "open", "http://hub.localhost:59999/plain/"], capture_output=True, text=True)
        self.assertIn("reader@example.com", page.stdout)
        self.assertIn("HTTP 403", verify(self.project, "try", "/notes/", "load", "--as", "reader"))
        self.assertEqual(seed(), before)

    def test_unsafe_places_are_refused(self):
        secret = self.project / "code/shared/.env"
        secret.touch()
        self.addCleanup(secret.unlink, missing_ok=True)
        self.assertIn("Refusing to mount code/shared/.env", verify(self.project, "try", "/", "--as", "anon", ok=False))
        secret.unlink()
        link = self.project / "config/sql/outside.sql"
        link.symlink_to("../../../outside.sql")
        self.addCleanup(link.unlink)
        self.assertIn("leads outside", verify(self.project, "try", "/", "--as", "anon", ok=False))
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
    def test_another_tools_stack_of_the_same_name_is_left_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = make_project(Path(temporary) / "taken")
            stack = verify_stack.Stack(verify_stack.run_name(project), project)
            label = f"{verify_stack.LABEL}={stack.name}"  # As disposable.py makes them, with no worktree
            self.addCleanup(lambda: verify_stack.docker("network", "rm", stack.name))
            verify_stack.docker("network", "create", "--internal", "--label", label, "--subnet",
                                next(verify_stack.available_subnets()), stack.name)
            self.addCleanup(lambda: verify_stack.docker("rm", "-f", stack.name + "-db"))
            verify_stack.docker("run", "-d", "--name", stack.name + "-db", "--network", stack.name,
                                "--label", label, verify_stack.GATEWAY_IMAGE)
            for command in ("up", "down"):
                output = verify(project, command, ok=False)
                self.assertIn("isn't this stack's", output)
                self.assertNotIn("Building", output)
            self.assertEqual(verify_stack.docker("inspect", "-f", "{{.State.Running}}", stack.name + "-db"), "true")
            stack.path.mkdir()
            self.addCleanup(shutil.rmtree, stack.path)
            (stack.path / "revision").touch()
            with self.assertRaisesRegex(verify_stack.Problem, "isn't this stack's"):
                stack.check_folder()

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
