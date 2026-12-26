"""The stack behind scripts/verify: one disposable copy of the working tree per git worktree.
See docs/verification-cli.md."""
import argparse
from contextlib import contextmanager, suppress
from email.message import Message
import fcntl
import hashlib
import http.client
from http.cookiejar import DefaultCookiePolicy, LWPCookieJar
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request

from disposable import LABEL, ROOT, Run, Session, command, docker, hub_env

WORKTREE = LABEL + ".worktree"
GATEWAY_IMAGE = "caddy:2-alpine"
DATABASE_IMAGE = "postgres:18"
KEYS = ("gateway", "hub", "db")
# A stack made by another revision of this file is rebuilt, never guessed at.
TOOL = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
SECRET_FILES = {".env", "production.env", "secrets.env"}
ENGINE_UID = 65532
BODY_LIMIT, ROW_LIMIT, VALUE_LIMIT = 4000, 40, 80
# What an edit needs before the next request can see it, from least to most.
NOTHING, INIT, RESTART, RESEED = range(4)
DEFAULTS = {
    "database_image": DATABASE_IMAGE, "fixture": None, "fixture_setting": None, "apps": ["hub"],
    "cast": {"admin": {"app": "hub", "email": "admin@example.com"}},
}
# Columns that hold credentials or a session, even synthetic ones, stay out of printed rows.
HIDDEN = re.compile(r"token|secret|password|cookie|device_id|signing_key|(^|_)(auth|session_scope|"
                    r"cgi_scope|request_scope|form_scope)$")

# Run in the page: how far it scrolls sideways, and the outermost elements that stick out.
OVERFLOW = """JSON.stringify((() => {
    const width = document.documentElement.clientWidth;
    const out = [...document.body.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > width + 1);
    return { url: location.href, title: document.title, width, scroll: document.documentElement.scrollWidth,
             wide: out.filter(e => !out.includes(e.parentElement)).slice(0, 5).map(e =>
                 e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].map(c => '.' + c).join('')) };
})())"""

JOURNAL = """
CREATE SCHEMA moopa_verify;
CREATE TABLE moopa_verify.change_log (
    id bigserial PRIMARY KEY, table_name text NOT NULL, op text NOT NULL,
    pk jsonb, old_row jsonb, new_row jsonb, txid xid8 NOT NULL DEFAULT pg_current_xact_id()
);
CREATE FUNCTION moopa_verify.record() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE before jsonb; after jsonb;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN before := to_jsonb(OLD); END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN after := to_jsonb(NEW); END IF;
    INSERT INTO moopa_verify.change_log (table_name, op, pk, old_row, new_row)
    VALUES (TG_TABLE_NAME, TG_OP,
            (SELECT jsonb_object_agg(k, coalesce(after, before) -> k) FROM unnest(TG_ARGV) k), before, after);
    RETURN NULL;
END $$;
DO $$
DECLARE t record;
BEGIN
    FOR t IN
        SELECT c.oid::regclass AS name, (
            SELECT string_agg(quote_literal(a.attname), ',' ORDER BY a.attnum)
            FROM pg_index i JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY (i.indkey)
            WHERE i.indrelid = c.oid AND i.indisprimary) AS pk
        FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND NOT c.relispartition
          AND c.relname NOT IN ('cf_session_data_rcfml', 'spatial_ref_sys', 'moo_signin_request')
    LOOP
        EXECUTE format('CREATE TRIGGER moopa_verify_rows AFTER INSERT OR UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION moopa_verify.record(%s)', t.name, coalesce(t.pk, ''));
        EXECUTE format('CREATE TRIGGER moopa_verify_truncate AFTER TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION moopa_verify.record()', t.name);
    END LOOP;
END $$;
"""


class Problem(RuntimeError):
    """Something the person running the command can act on."""


class Unreadable(Problem):
    """A file the engine's user can't read."""


def quiet(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except Problem:
        raise
    except RuntimeError:
        return None


def inspect_networks(names):
    """The named networks that still exist. Another worktree's can go between listing it and looking at it."""
    if not names:
        return []
    return json.loads(subprocess.run(["docker", "network", "inspect", *names], capture_output=True).stdout or "[]")


# ---------------------------------------------------------------------------- the machine and the checkout


def check_machine():
    if os.environ.get("APP_ENVIRONMENT", "").lower() in ("production", "staging"):
        raise Problem("APP_ENVIRONMENT names a hosted environment. verify runs on a development machine only.")
    endpoint = shutil.which("docker") and (os.environ.get("DOCKER_HOST") or quiet(
        docker, "context", "inspect", "-f", "{{.Endpoints.docker.Host}}"))
    if not endpoint:
        raise Problem("Docker isn't available. Install or start it, then try again.")
    if not endpoint.startswith("unix://"):
        raise Problem("Docker's endpoint isn't a local Unix socket. verify never uses a remote engine: "
                      "unset DOCKER_HOST or choose a local context (docker context use).")
    if quiet(docker, "version", "-f", "{{.Server.Version}}") is None:
        raise Problem("Docker isn't answering. Start it, then try again.")
    # The builder named after a context is that engine's own, so a selected remote builder is never used.
    os.environ["BUILDX_BUILDER"] = "default" if os.environ.get("DOCKER_HOST") else docker("context", "show")
    os.environ["BUILDX_NO_DEFAULT_ATTESTATIONS"] = "1"


def git(directory, *args):
    return quiet(command, "git", "-C", str(directory), *args)


def find_worktree():
    here = Path.cwd()
    parent = git(here, "rev-parse", "--show-superproject-working-tree")
    top = parent or git(here, "rev-parse", "--show-toplevel")
    if not top or not (Path(top) / "code/moopa").is_dir():
        raise Problem("Run verify from a Moopa project: a git checkout with Moopa at code/moopa.")
    return Path(top).resolve()


def run_name(worktree):
    common = git(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = Path(common)
    repo = (main.parent if main.name == ".git" else main).name.lower().removesuffix(".git")
    repo = re.sub(r"[^a-z0-9]+", "-", repo).strip("-")
    if not re.match("[a-z]", repo):
        repo = ("p-" + repo).strip("-")
    return repo[:20].strip("-") + "-" + hashlib.sha256(str(worktree).encode()).hexdigest()[:8]


def read_settings(worktree):
    path = worktree / "config/verification.json"
    try:
        given = json.loads(path.read_text()) if path.exists() else {}
    except ValueError as error:
        raise Problem(f"config/verification.json isn't valid JSON: {error}") from None

    def need(condition, message):
        if not condition:
            raise Problem("config/verification.json: " + message)

    need(isinstance(given, dict), "expected an object")
    need(not (unknown := set(given) - set(DEFAULTS)), "unknown setting " + ", ".join(sorted(unknown)))
    settings = DEFAULTS | given
    need(isinstance(settings["database_image"], str) and re.match("[a-z0-9]", settings["database_image"]),
         "database_image must be an image name")
    apps = settings["apps"]
    need(isinstance(apps, list) and "hub" in apps and len(apps) == len(set(map(str, apps))),
         "apps must be a list of different apps that includes hub")
    for app in apps:
        need(isinstance(app, str) and re.fullmatch("[a-z][a-z0-9_-]*", app)
             and (worktree / "code/apps" / app).is_dir(), f"no app at code/apps/{app}")
    if settings["fixture"] is not None:
        need(isinstance(settings["fixture"], str), "fixture must be a path")
        fixture = (worktree / settings["fixture"]).resolve()
        need(fixture.is_relative_to(worktree) and fixture.suffix == ".sql" and fixture.is_file(),
             "fixture must be a .sql file inside the project")
    if settings["fixture_setting"] is not None:
        need(re.fullmatch(r"[a-z_]+\.[a-z_]+", str(settings["fixture_setting"])),
             "fixture_setting must be a PostgreSQL setting name such as <project>.disposable")
    need(isinstance(settings["cast"], dict), "cast must be an object of actors")
    for actor, person in settings["cast"].items():
        need(re.fullmatch("[a-z][a-z0-9_-]*", actor) and actor != "anon", f"{actor} can't be an actor's name")
        need(isinstance(person, dict) and set(person) == {"app", "email"} and person["app"] in apps,
             f"{actor} needs an email and one of the apps")
        need(re.fullmatch(r"[a-zA-Z0-9._+-]+@example\.com", str(person["email"])),
             f"{actor} needs a synthetic example.com email")
    return settings


def needs(path, existed, exists):
    """What a changed file (a path from the project root) needs before the next request."""
    name = PurePosixPath(path)
    folders = name.parts[:-1]
    if name.suffix == ".sql" or folders[0] != "code":
        return RESEED
    if path == "code/www/.cfconfig.json":
        return RESTART
    if name.suffix == ".cfc":
        if any(folder.startswith("tables") for folder in folders):
            return RESEED
        return RESEED if "routes" in folders and not (existed and exists) else INIT
    return INIT if name.suffix == ".json" and "_static" not in folders else NOTHING


def available_subnets():
    networks = inspect_networks(docker("network", "ls", "-q").split())
    taken = [ipaddress.ip_network(config["Subnet"]) for network in networks
             for config in network["IPAM"]["Config"] or [] if config.get("Subnet")]
    pool = list(ipaddress.ip_network("10.213.0.0/16").subnets(new_prefix=28))
    start = secrets.randbelow(len(pool))
    for subnet in pool[start:] + pool[:start]:
        if not any(subnet.version == other.version and subnet.overlaps(other) for other in taken):
            yield str(subnet)


@contextmanager
def locked(worktree):
    """One verify command at a time per worktree: the lock is on its folder, so it leaves nothing behind."""
    folder = os.open(worktree, os.O_RDONLY)
    try:
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Waiting for another verify command in this worktree", file=sys.stderr)
            fcntl.flock(folder, fcntl.LOCK_EX)
        yield
    finally:
        os.close(folder)


# ---------------------------------------------------------------------------- requests


class Visitor(Session):
    """A Session that talks to one app through the stack's gateway, as a browser on this machine would."""

    def __init__(self, stack, app, jar=None, timeout=300):
        self.port = stack.state["port"]
        self.host = f"{app}.localhost:{self.port}"
        self.origin = "http://" + self.host
        # Browsers treat http://*.localhost as trustworthy and send it Secure cookies.
        self.cookies = LWPCookieJar(str(jar) if jar else None,
                                    policy=DefaultCookiePolicy(secure_protocols=("http", "https")))
        if jar and jar.exists():
            self.cookies.load(ignore_discard=True, ignore_expires=True)
        self.started, self.timeout = False, timeout
        self.headers = Message()

    def save(self):
        self.cookies.save(ignore_discard=True)
        os.chmod(self.cookies.filename, 0o600)

    def encode(self, path):
        if not path.startswith("/") or path.startswith("//") or re.search(r"[\x00-\x20\x7f#\\]", path):
            raise Problem("Give a path on the app, such as /orders/?page=2")
        return quote(path, safe="/?&=%+-._~:@!$'()*,;[]")

    def request(self, path, *, form=None, obj=None):
        path = self.encode(path)
        headers = {"Host": self.host, "Origin": self.origin, "Referer": self.origin + "/"}
        data = None
        if form is not None:
            data, headers["Content-Type"] = urlencode(form), "application/x-www-form-urlencoded"
        if obj is not None:
            data = json.dumps(obj)
            headers["Content-Type"] = "application/json"
        if obj is not None or "X-Endpoint=" in path:  # As the pages' own req() asks for an endpoint
            headers["X-Fetch-Request"] = "true"
        exchange = Request(self.origin + path)
        self.cookies.add_cookie_header(exchange)
        if exchange.has_header("Cookie"):
            headers["Cookie"] = exchange.get_header("Cookie")
        # Not every resolver knows *.localhost, so the connection names the address itself.
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            connection.request("GET" if data is None else "POST", path,
                               None if data is None else data.encode(), headers)
            response = connection.getresponse()
            body = response.read()
        except (OSError, http.client.HTTPException) as error:
            raise RuntimeError(f"The app didn't answer ({type(error).__name__})") from None
        finally:
            connection.close()
        if response.status == 502 and not response.headers.get("Content-Type"):
            raise RuntimeError("Hub isn't answering the gateway")
        self.cookies.extract_cookies(response, exchange)
        self.headers = response.headers
        self.location = response.headers.get("Location", "")
        self.redirect = urlsplit(self.location).path
        return response.status, body


# ---------------------------------------------------------------------------- the stack


class Stack(Run):
    def __init__(self, name, worktree):
        super().__init__(name)
        self.worktree = Path(worktree)
        self.code = self.worktree / "code"
        self.tag = self.name + ":local"
        self.ids, self.state = {}, {}
        if (self.path / "state.json").is_file():
            state = json.loads((self.path / "state.json").read_text())
            self.state = state if state.get("tool") == TOOL else {}

    def save_state(self, **changes):
        self.state |= changes | {"tool": TOOL}
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.mkdir(mode=0o700, exist_ok=True)
        draft = self.path / "state.new"
        with open(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            json.dump(self.state, file)
        draft.replace(self.path / "state.json")

    # Containers and networks are found by exact name and label, so a run interrupted at any point can be
    # recovered, and nothing else that carries the run's label is ever taken for its own.
    def _record(self, key, value):
        self.ids[key] = value

    def _network(self):
        if "network" not in self.ids:
            network, _, identity = docker("network", "inspect", "-f", '{{.Id}} {{.Internal}} {{index .Labels "'
                                          + LABEL + '"}}', self.name).partition(" ")
            if identity != "true " + self.name:
                raise Problem(f"Docker's network {self.name} isn't this stack's. Inspect it before going on.")
            self.ids["network"] = network
        return self.ids["network"]

    def _container(self, key):
        if key not in self.ids:
            found = json.loads(docker("container", "inspect", f"{self.name}-{key}"))[0]
            self._check(key, found)
            self.ids[key] = found["Id"]
        return self.ids[key]

    def _check(self, key, found):
        attached = {n["NetworkID"] for n in found["NetworkSettings"]["Networks"].values()}
        allowed = {quiet(self._network) or ""}
        if key == "gateway":
            allowed.add(docker("network", "inspect", "-f", "{{.Id}}", "bridge"))
        if found["Config"]["Labels"].get(LABEL) != self.name or not attached - {""} <= allowed:
            raise Problem(f"The container {self.name}-{key} isn't this stack's. Inspect it before going on.")

    def running(self):
        try:
            states = docker("inspect", "--type", "container", "-f", "{{.State.Running}} {{.State.StartedAt}}",
                            *(self._container(key) for key in KEYS)).splitlines()
            # The database lives in memory, so one that has started again since is empty.
            return ("phase" in self.state and all(state.startswith("true ") for state in states)
                    and states[KEYS.index("db")] == self.state["database_started"])
        except Problem:
            raise
        except RuntimeError:
            return False

    def require_running(self):
        if not self.running():
            raise Problem("This worktree has no running stack, or one that needs rebuilding. Run verify up.")

    # -------------------------------------------------------------- the database

    def psql(self, statements, database="verification", doing="run SQL"):
        result = subprocess.run(
            ["docker", "exec", "-i", self._container("db"), "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
             "-U", "postgres", "-d", database], input=statements.encode(), capture_output=True)
        if result.returncode:
            reason = [line for line in result.stderr.decode(errors="replace").splitlines() if "ERROR:" in line]
            hint = (" Choose an image that has it: database_image in config/verification.json."
                    if any("extension" in line for line in reason) else "")
            raise Problem(f"Couldn't {doing}: " + (reason or ["the database didn't answer"])[0].rstrip(".")
                          + "." + hint)
        return result.stdout.decode().strip()

    def sql(self, statements):
        return self.psql(statements)

    def copy_database(self, source, target):
        # Nothing may be connected to the source, and nothing may reconnect while it is copied.
        self.psql(f"""ALTER DATABASE {source} ALLOW_CONNECTIONS false;
            SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{source}';
            DROP DATABASE IF EXISTS {target} WITH (FORCE);
            CREATE DATABASE {target} TEMPLATE {source} STRATEGY FILE_COPY;""", "postgres", "copy the database")

    # -------------------------------------------------------------- the working tree

    def scan(self):
        """Every file whose edit the stack must act on, as {path: [mtime, size, hash]}. Refuses a tree that
        holds an environment file, or one the engine can't read."""
        before, files = self.state.get("files", {}), {}
        everyone = sys.platform == "linux" and self.state.get("user") is None
        framework = self.code / "moopa"
        for folder, folders, names in os.walk(self.code):
            here = Path(folder)
            if here == self.code / "www":
                folders[:] = [name for name in folders if name != "logs"]
            folders[:] = [name for name in folders if name not in (".git", "node_modules")]
            for name in names + folders:
                path = here / name
                info = path.lstat()
                if name in SECRET_FILES:
                    raise Problem(f"Refusing to mount {path.relative_to(self.worktree)}: "
                                  "move environment files out of ./code.")
                if path.is_symlink():
                    continue
                public = 0o005 if name in folders else 0o004
                if not os.access(path, os.R_OK) or everyone and info.st_mode & public != public:
                    raise Unreadable(f"The engine can't read {path.relative_to(self.worktree)} "
                                     f"(as user {ENGINE_UID}). Fix its permissions, or run verify up again.")
            if here == framework:
                folders[:] = [name for name in folders if name not in ("scripts", "docs", ".agents")]
            for name in names:
                path = here / name
                if path.suffix in (".cfc", ".json") or path == framework / "config/init/cloudflare.sql":
                    files[str(path.relative_to(self.worktree))] = path
        for path in [*(self.worktree / "config/sql").rglob("*.sql"),
                     *([self.worktree / self.settings["fixture"]] if self.settings["fixture"] else [])]:
            files[str(path.relative_to(self.worktree))] = path
        result = {}
        for name, path in files.items():
            info = path.stat()
            stamp = [info.st_mtime_ns, info.st_size]
            old = before.get(name)
            result[name] = old if old and old[:2] == stamp else [
                *stamp, hashlib.sha256(path.read_bytes()).hexdigest()]
        return result

    def sync(self):
        """Bring the running stack in line with the working tree, doing no more than the edits need."""
        self.settings = read_settings(self.worktree)
        self.settings, had = self.wanted(), self.state["settings"]
        if any(self.settings[key] != had[key] for key in ("apps", "database_image")):
            raise Problem("config/verification.json changed the apps or the database image. Run verify up.")
        files, before = self.scan(), self.state["files"]
        changed = [name for name in sorted(files.keys() | before.keys())
                   if files.get(name, [0])[-1] != before.get(name, [0])[-1]]
        level = max([needs(name, name in before, name in files) for name in changed], default=NOTHING)
        if self.settings != had or self.state["phase"] == "seeding":
            level = RESEED
        if changed:
            time.sleep(.05)  # The engine's development mode can miss a file written an instant ago.
        if level == RESEED:
            why = ", ".join([name for name in changed if needs(name, name in before, name in files) == RESEED][:3])
            if self.state["phase"] == "seeding":
                why = "no finished seed"
            print(f"Reseeding the verification database: {why or 'config/verification.json'}", flush=True)
            self.reseed(files)
        else:
            if level == RESTART:
                self.restart()
            if self.state["phase"] == "restoring":
                self.save_state(edited=self.state["edited"] or level != NOTHING)
                self.reset()
            elif level != NOTHING:
                self.save_state(edited=True)
                self.start_apps(reload=level == INIT)
                print("Re-initialised " + ", ".join(self.settings["apps"]), flush=True)
            self.save_state(files=files)
        return level == RESEED

    def wanted(self):
        if not self.state.get("empty"):
            return self.settings
        # Without the fixture, only the configured sysadmin has an account.
        return self.settings | {"fixture": None, "cast": DEFAULTS["cast"]}

    # -------------------------------------------------------------- the apps

    def _visitor(self):
        return Visitor(self, "hub")

    def wait(self):
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                return Visitor(self, "hub", timeout=30).request("/_moopa/static/moopa.css")
            except RuntimeError:
                time.sleep(.05)
        raise Problem("Hub didn't start. See verify logs.")

    def log(self, tail):
        result = subprocess.run(["docker", "logs", "--tail", str(tail), self._container("hub")],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        text = result.stdout.decode(errors="replace")
        for name in ("PROJECT_DSN_PASSWORD", "DEPLOY_KEY", "CLOUDFLARE_ASSETS_SIGNING_KEY_B64"):
            text = text.replace(self.state["env"][name], "[hidden]")
        return text

    def last_error(self):
        """The engine names what stopped an app starting in its own log only."""
        errors = [line.partition(" ERROR ")[2] for line in self.log(50).splitlines() if " ERROR " in line]
        return errors[-1].partition("] ")[2][:1000] if errors else "see verify logs"

    def restart(self):
        docker("restart", "-t", "0", self._container("hub"))
        self.wait()

    def start_apps(self, reload=False):
        """Start every app, or restart it to pick up edits, and check Hub finds the database as the code
        defines it."""
        if reload:
            for app in self.settings["apps"]:
                status, body = Visitor(self, app).request("/?init", form={})
                if status == 500:
                    raise Problem(f"{app} doesn't start: {self.last_error()}")
                if status != 200:
                    raise Problem(f"{app} wasn't re-initialised (HTTP {status}): {body.decode(errors='replace')[:300]}")
        gate = "/setup/" if (self.code / "shared/lib/setup_gate.cfc").exists() else "/"
        for app in self.settings["apps"]:
            # The schema preview answers without a session or a route, once the app has started.
            status, body = Visitor(self, app).request(gate + "?deploy=" + self.state["env"]["DEPLOY_KEY"])
            if status == 500:
                raise Problem(f"{app} doesn't start: {self.last_error()}")
            text = body.decode(errors="replace").strip()
            if app == "hub" and (status != 200 or text != "NOTHING TO DEPLOY"):
                raise Problem("The database differs from the table definitions. verify reseed rebuilds it.\n"
                              + text[:BODY_LIMIT])

    def reseed(self, files):
        """Rebuild the database from nothing and keep the result as the seed. The images stay."""
        self.save_state(phase="seeding")
        docker("stop", "-t", "0", self._container("hub"))
        self.psql("""DROP DATABASE IF EXISTS seed WITH (FORCE);
            DROP DATABASE IF EXISTS verification WITH (FORCE);
            CREATE DATABASE verification;""", "postgres", "empty the database")
        for script in ("config/sql/moopa_init.sql", "code/moopa/config/init/cloudflare.sql"):
            if (self.worktree / script).is_file():
                self.psql((self.worktree / script).read_text(), doing="run " + script)
        docker("start", self._container("hub"))
        self.wait()
        statements = quiet(self._preview, self.state["env"]["DEPLOY_KEY"], initial=True)
        if statements is None:
            raise Problem("hub doesn't give the schema for an empty database: " + self.last_error())
        self.psql("BEGIN;\n" + statements + "\nCOMMIT;", doing="apply the schema")
        self.restart()
        self.start_apps()
        self.settings = self.wanted()
        if self.settings["fixture"]:
            markers = ["moopa.disposable"] + [m for m in [self.settings["fixture_setting"]] if m]
            self.psql("".join(f"SET {marker} = 'on';\n" for marker in markers)
                      + (self.worktree / self.settings["fixture"]).read_text(),
                      doing="load " + self.settings["fixture"])
        shutil.rmtree(self.path / "cookies", ignore_errors=True)
        (self.path / "cookies").mkdir(mode=0o700)
        for actor in self.settings["cast"]:
            self.sign_in(actor, self.settings["cast"][actor]["app"])
        self.psql(JOURNAL, doing="install the change journal")
        self.copy_database("verification", "seed")
        self.psql("""ALTER DATABASE seed ALLOW_CONNECTIONS false;
            ALTER DATABASE verification ALLOW_CONNECTIONS true;""", "postgres")
        shutil.rmtree(self.path / "seed-cookies", ignore_errors=True)
        shutil.copytree(self.path / "cookies", self.path / "seed-cookies")
        self.start_apps()
        self.save_state(phase="ready", files=files, edited=False, settings=self.settings)

    def reset(self):
        self.save_state(phase="restoring")
        self.copy_database("seed", "verification")
        shutil.rmtree(self.path / "cookies", ignore_errors=True)
        shutil.copytree(self.path / "seed-cookies", self.path / "cookies")
        # Routes and endpoints registered since the seed was made aren't in it: the apps register them again.
        self.start_apps(reload=self.state["edited"])
        self.save_state(phase="ready")

    # -------------------------------------------------------------- people

    def jar(self, actor, app):
        return self.path / "cookies" / f"{actor}@{app}"

    def sign_in(self, actor, app):
        email = self.settings["cast"][actor]["email"]
        self.jar(actor, app).unlink(missing_ok=True)
        visitor = Visitor(self, app, self.jar(actor, app))
        try:
            visitor.login(email)
        except (RuntimeError, ValueError) as error:
            raise Problem(f"{actor} ({email}) can't sign in to {app}: {error}. Does the fixture give that app a "
                          "profile with this email and can_login?") from None
        visitor.save()
        # Every sign-in comes from one address, which Moopa limits to a few at a time.
        self.psql(f"DELETE FROM moo_signin_request WHERE email = lower('{email}') "
                  "AND request_ip IS NOT NULL")
        return visitor

    # -------------------------------------------------------------- containers

    def build(self, fresh):
        print("Building the project's image", flush=True)
        result = subprocess.run(["docker", "build", "--tag", self.tag, "--label", LABEL + "=" + self.name,
                                 *(["--no-cache"] if fresh else []), str(self.worktree)], capture_output=True)
        if result.returncode:
            raise Problem("docker build failed:\n" + "\n".join(
                result.stderr.decode(errors="replace").splitlines()[-30:]))
        return docker("image", "inspect", "-f", "{{.Id}}", self.tag)

    def make_logs_folder(self):
        # The engine's log folder is mounted over the read-only code, which needs it to exist.
        logs = self.code / "www/logs"
        if not logs.is_dir():
            if git(self.worktree, "check-ignore", "code/www/logs/engine.log") is None:
                raise Problem("code/www/logs doesn't exist and git doesn't ignore it. Add logs/ to .gitignore.")
            logs.mkdir()

    def start_gateway(self):
        for _ in range(5):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            hosts = [f"{app}.localhost" for app in self.settings["apps"]]
            routes = [{"match": [{"host": hosts}], "handle": [
                          {"handler": "reverse_proxy", "upstreams": [{"dial": self.name + "-hub:80"}]}]},
                      {"handle": [{"handler": "static_response", "status_code": 421}]}]
            config = {"admin": {"disabled": True}, "apps": {"http": {"servers": {"gateway": {
                "listen": [":80"], "automatic_https": {"disable": True}, "routes": routes}}}}}
            try:
                self._start("gateway", GATEWAY_IMAGE, {"GATEWAY": json.dumps(config)}, *self.label(),
                            "-p", f"127.0.0.1:{port}:80", "--cap-drop", "ALL", "--cap-add", "NET_BIND_SERVICE",
                            "--security-opt", "no-new-privileges", networks=["bridge"],
                            args=["sh", "-c", 'printf %s "$GATEWAY" > /tmp/gateway.json && '
                                              "exec caddy run --config /tmp/gateway.json"])
                return self.save_state(port=port)
            except RuntimeError:  # Something else took the port first.
                quiet(docker, "rm", "-fv", f"{self.name}-gateway")
        raise Problem("The gateway didn't start.")

    def start_hub(self, image):
        self.save_state(image=image)
        self._start("hub", image, self.state["env"], *self.label(), "--no-healthcheck",
                    *(["--user", self.state["user"]] if self.state["user"] else []),
                    "-v", f"{self.code}:/var/www/code:ro", "--tmpfs", "/var/www/code/www/logs:mode=1777")

    def label(self):
        return "--label", f"{WORKTREE}={self.worktree}"

    def create_network(self, subnet):
        def create(*options):
            docker("network", "create", "--internal", "--label", LABEL + "=" + self.name, *self.label(),
                   *options, self.name)
            return True

        if subnet:
            if quiet(create, "--subnet", subnet) is None:
                raise Problem("Docker refused that subnet. Choose an unused private one.")
        elif quiet(create) is None:
            # Usually Docker's own address pool is used up, so take a small range nothing else has.
            subnets = available_subnets()
            if not any(quiet(create, "--subnet", next(subnets, "")) for _ in range(5)):
                raise Problem("Docker couldn't create a network. Name an unused private range with --subnet.")

    def up(self, *, rebuild, empty, subnet):
        self.settings = read_settings(self.worktree)
        for image in (self.settings["database_image"], GATEWAY_IMAGE):
            if quiet(docker, "image", "inspect", "-f", "{{.Id}}", image) is None:
                if image not in (DATABASE_IMAGE, GATEWAY_IMAGE):  # Its name may only mean something on this machine.
                    raise Problem(f"There is no image {image} on this machine, and verify doesn't fetch a project's own "
                                  "database_image. Build it as the project or its operator describes, or docker pull "
                                  "it if it is published, then run verify up again.")
                print("Fetching " + image, flush=True)
                if quiet(docker, "pull", "-q", image) is None:
                    raise Problem(f"There is no image {image} here, and it couldn't be fetched.")
        self.make_logs_folder()
        user, self.state["user"] = self.state.get("user"), None
        try:
            self.scan()
        except Unreadable:
            if sys.platform != "linux":
                raise
            self.state["user"] = f"{os.getuid()}:{os.getgid()}"
            self.scan()
        image, old = self.build(rebuild), self.state.get("image")
        reused = (not rebuild and self.running() and all(
            self.wanted()[key] == self.state["settings"][key] for key in ("apps", "database_image")))
        if reused:
            if empty != self.state["empty"]:
                self.save_state(empty=empty, phase="seeding")
            if image != old or user != self.state["user"]:
                docker("rm", "-fv", self._container("hub"))
                del self.ids["hub"]
                self.start_hub(image)
                self.wait()
                if not self.sync():
                    self.start_apps()
            else:
                self.sync()
        else:
            user = self.state["user"]
            self.remove()
            password, key = secrets.token_hex(32), secrets.token_hex(32)
            self.save_state(worktree=str(self.worktree), user=user, empty=empty, settings=self.settings)
            self.create_network(subnet)
            self.start_gateway()
            address = "http://{}.localhost:" + str(self.state["port"])
            self.save_state(files={}, env=hub_env(
                self.name + "-db", password, key, address.format("hub"), RUSTCFML_MODE="dev",
                **{re.sub("[^A-Z0-9]", "_", app.upper()) + "_BASE_URL": address.format(app)
                   for app in self.settings["apps"]}))
            self._start("db", self.settings["database_image"],
                        dict(POSTGRES_DB="verification", POSTGRES_PASSWORD=password,
                             POSTGRES_INITDB_ARGS="-c fsync=off -c full_page_writes=off"),
                        *self.label(), "--tmpfs", "/var/lib/postgresql:rw")
            self._database_ready(self._container("db"))
            self.save_state(phase="seeding", database_started=docker(
                "inspect", "-f", "{{.State.Running}} {{.State.StartedAt}}", self._container("db")))
            self.start_hub(image)
            self.reseed(self.scan())
        self.remove_images(keep=image)
        return reused

    def remove_images(self, keep=None):
        # Labelled with the stack's name, so an image is never shared with anything else.
        for image in set(docker("image", "ls", "-aq", "--no-trunc", "--filter",
                                f"label={LABEL}={self.name}").split()) - {keep}:
            quiet(docker, "image", "rm", image)

    def owned(self):
        """This stack's containers, after checking that nothing else is labelled or attached as part of it."""
        ids = docker("ps", "-aq", "--no-trunc", "--filter", f"label={LABEL}={self.name}").split()
        found = {c["Name"].lstrip("/"): c for c in json.loads(docker("container", "inspect", *ids))} if ids else {}
        ours = {}
        for key in KEYS:
            container = found.pop(f"{self.name}-{key}", None)
            if container:
                self._check(key, container)
                ours[key] = container["Id"]
            elif quiet(docker, "container", "inspect", "-f", "{{.Id}}", f"{self.name}-{key}"):
                raise Problem(f"The container {self.name}-{key} isn't this stack's. Inspect it before going on.")
        others = set(found)
        if quiet(self._network):
            members = json.loads(docker("network", "inspect", self._network()))[0]["Containers"] or {}
            others |= {member["Name"] for cid, member in members.items() if cid not in ours.values()}
        if others:
            raise Problem(f"Refusing to remove {self.name}: {', '.join(sorted(others))} still belongs to it or "
                          "uses its network. Remove that first if it is yours.")
        return ours

    def remove(self):
        ours = self.owned()
        self.close_browsers()
        for cid in ours.values():
            docker("rm", "-fv", cid)
        if quiet(self._network):
            docker("network", "rm", self._network())
        if self.path.is_dir() and not self.path.is_symlink():
            shutil.rmtree(self.path)
        self.ids, self.state = {}, {}

    def down(self):
        self.remove()
        self.remove_images()

    # -------------------------------------------------------------- one request

    def visitor(self, actor, app):
        """The visitor for an actor on an app, signed in again when its session has run out."""
        if actor == "anon":
            return Visitor(self, app)
        jar = self.jar(actor, app)
        if jar.exists():
            visitor = Visitor(self, app, jar)
            session = next((c.value for c in visitor.cookies if c.name == "CFID"), "").replace("'", "")
            if self.psql(f"""SELECT count(*) FROM cf_session_data_rcfml
                             WHERE cfid = '{session}' AND expires_at > extract(epoch FROM now())""") != "0":
                return visitor
            print(f"{actor}'s session had run out; signed in again")
        visitor = self.sign_in(actor, app)
        self.keep_session(visitor)
        return visitor

    def keep_session(self, visitor):
        """Add a session made since the seed to it, so a reset leaves it, and a browser using it, signed in."""
        session = next(c.value for c in visitor.cookies if c.name == "CFID").replace("'", "")
        row = self.psql(f"""SELECT format('INSERT INTO cf_session_data_rcfml (cfid, app_name, expires_at, data)
            VALUES (%L, %L, %L, %L);', cfid, app_name, expires_at, data)
            FROM cf_session_data_rcfml WHERE cfid = '{session}'""")
        self.psql("ALTER DATABASE seed ALLOW_CONNECTIONS true", "postgres")
        try:
            self.psql(row, "seed")
        finally:
            self.psql("ALTER DATABASE seed ALLOW_CONNECTIONS false", "postgres")
        shutil.copy2(visitor.cookies.filename, self.path / "seed-cookies")

    def journal(self, since):
        return json.loads(self.psql(f"""SELECT coalesce(json_agg(c ORDER BY c.id), '[]')
            FROM moopa_verify.change_log c WHERE c.id > {int(since)}"""))

    def choose(self, actor, app):
        cast = self.settings["cast"]
        if actor != "anon" and actor not in cast:
            raise Problem(f"There is no actor {actor}. Use anon or one of: {', '.join(cast)}")
        app = app or (self.settings["apps"][0] if actor == "anon" else cast[actor]["app"])
        if app not in self.settings["apps"]:
            raise Problem(f"There is no app {app}. Use one of: {', '.join(self.settings['apps'])}")
        return app

    def attempt(self, path, endpoint, *, actor, app, obj, form, reset, diff):
        self.require_running()
        reseeded = self.sync()
        if reset and not reseeded:
            self.reset()
        app = self.choose(actor, app)
        visitor = self.visitor(actor, app)
        if endpoint:
            path += ("&" if "?" in path else "?") + urlencode({"X-Endpoint": endpoint})
            obj = {} if obj is None and form is None else obj
        since = int(self.psql("SELECT coalesce(max(id), 0) FROM moopa_verify.change_log"))
        started = time.monotonic()
        status, body = visitor.request(path, form=form, obj=obj)
        elapsed = time.monotonic() - started
        if actor != "anon":
            visitor.save()
        changes = self.journal(since) if diff or status == 500 else []
        failure = None
        if status == 500:
            for _ in range(20):  # The error log is written just after the answer.
                failure = next((c["new_row"] for c in changes if c["table_name"] == "moo_error_log"
                                and c["op"] == "INSERT"), None)
                if failure:
                    break
                time.sleep(.05)
                changes = self.journal(since)
        self.report(visitor, actor, app, status, body, elapsed)
        if status == 500:
            print(f"error: {failure['message']}\n  at {failure['line']}" if failure and failure["message"]
                  else "The engine's last logged error: " + self.last_error())
        if diff:
            print_changes(changes)
        return 1 if status >= 500 else 0

    # -------------------------------------------------------------- one page in a browser

    def browser(self, session, steps):
        """Run steps in one named agent-browser session, which stays open between commands. They go in on
        standard input, as they carry the actor's cookies."""
        settings = self.path / "browser.json"  # Nobody's own profile, saved state or remote browser.
        settings.write_text("{}")
        env = {name: value for name, value in os.environ.items()
               if not name.startswith("AGENT_BROWSER_") or name == "AGENT_BROWSER_EXECUTABLE_PATH"}
        result = subprocess.run(
            ["agent-browser", "--config", str(settings), "--session", session, "--json", "--allowed-domains",
             ",".join(f"{app}.localhost" for app in self.settings["apps"]), "batch"],
            input=json.dumps(steps), text=True, capture_output=True, env=env)
        try:
            answers = json.loads(result.stdout)
            assert len(answers) == len(steps)
            return answers
        except (ValueError, TypeError, AssertionError):
            raise Problem("agent-browser didn't answer. Check it with agent-browser doctor.") from None

    def look(self, path, *, actor, app, width, close):
        if not shutil.which("agent-browser"):
            raise Problem("look needs agent-browser: npm install -g agent-browser && agent-browser install")
        self.require_running()
        self.sync()
        app = self.choose(actor, app)
        visitor = self.visitor(actor, app)
        address = visitor.origin + visitor.encode(path)
        session = f"{self.name}-{app}-{actor}"
        picture = self.path / f"{app}-{actor}-{width}.png"
        cookies = [["cookies", "set", cookie.name, cookie.value, "--url", visitor.origin, "--httpOnly", "--secure",
                    "--sameSite", "Lax"] for cookie in visitor.cookies]
        steps = [["open"], ["set", "viewport", str(width), "844" if width < 600 else "800"], ["cookies", "clear"],
                 *cookies, ["console", "--clear"], ["network", "requests", "--clear"], ["errors"],
                 ["open", address], ["wait", "--load", "networkidle"], ["eval", OVERFLOW],
                 ["screenshot", str(picture), "--full"], ["console"], ["errors"], ["network", "requests"]]
        answers = self.browser(session, steps)
        before, opened, idle, page, shot, console, errors, network = answers[-8:]
        if close:
            self.browser(session, [["close"]])
        failed = next((answer for answer in [*answers[:-7], opened, page, console, errors, network]
                       if not answer["success"]), None)
        if failed and failed["command"][0] == "cookies":
            raise Problem("The browser didn't take the actor's session.")
        if failed:
            raise Problem(f"The browser couldn't {' '.join(failed['command'][:2])[:100]}: "
                          + hide_tokens(str(failed.get("error")))[:300])
        page = json.loads(page["result"]["result"])
        ours = {f"http://{name}.localhost:{self.state['port']}" for name in self.settings["apps"]}
        problems, outside = [], set()
        for message in console["result"]["messages"]:
            if message["type"] == "error":
                problems.append("console: " + message["text"])
        # errors --clear leaves them in place, so earlier pages' errors are skipped by number.
        problems += ["page error: " + error["text"]
                     for error in errors["result"]["errors"][len(before["result"]["errors"]):]]
        for request in network["result"]["requests"]:
            parts = urlsplit(request["url"])
            status = request.get("status")
            if f"{parts.scheme}://{parts.netloc}" in ours:
                if status and status >= 400:
                    problems.append(f"HTTP {status}: {request['method']} {request['url']}")
            elif parts.scheme in ("http", "https", "ws", "wss") and (not status or status >= 400):
                outside.add(parts.netloc)
        if page["scroll"] > page["width"]:
            problems.append(f"scrolls sideways: {page['scroll']}px of content in {page['width']}px"
                            + (f", from {', '.join(page['wide'])}" if page["wide"] else ""))
        print(f"{actor} on {app} at {width}px: {hide_tokens(page['url'])} \"{page['title']}\"")
        if not idle["success"]:
            print("The page was still loading when it was checked")
        for problem in problems:
            print("  " + hide_tokens(problem)[:500])
        if not problems:
            print("  no console errors, page errors, failed requests or sideways scrolling")
        if outside:
            print("Not loaded from outside the stack: " + ", ".join(sorted(outside)))
        if shot["success"]:
            os.chmod(picture, 0o600)
            print(f"screenshot: {picture}")
        if not close:
            print(f"Still open: agent-browser --session {session} snapshot -i")
        return 1 if problems else 0

    def close_browsers(self):
        if not shutil.which("agent-browser"):
            return
        listed = quiet(command, "agent-browser", "session", "list", "--json")
        for session in json.loads(listed)["data"]["sessions"] if listed else []:
            if session.startswith(self.name + "-"):
                quiet(command, "agent-browser", "--session", session, "close")

    def report(self, visitor, actor, app, status, body, elapsed):
        kind = visitor.headers.get("Content-Type", "").partition(";")[0]
        print(f"{actor} on {app}: HTTP {status} {kind} ({elapsed * 1000:.0f} ms)")
        if visitor.headers.get("X-Refusal"):
            print("X-Refusal: " + visitor.headers["X-Refusal"])
        if visitor.location:
            print("Location: " + hide_tokens(visitor.location))
        if not body.strip():
            return print("(empty body)")
        folder = self.path / "bodies"
        folder.mkdir(mode=0o700, exist_ok=True)
        number = self.state.get("bodies", 0) + 1
        self.save_state(bodies=number)
        for old in folder.glob(f"{number - 20}.*"):
            old.unlink()
        kinds = {"application/json": "json", "text/html": "html", "text/plain": "txt", "text/csv": "csv"}
        file = folder / f"{number}.{kinds.get(kind, 'bin')}"
        with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as target:
            target.write(body)
        if file.suffix != ".bin":
            text = body.decode(errors="replace")
            if kind == "text/html":  # The head is stylesheets and scripts.
                text = text[max(text.find("<main"), text.find("<body") if "<main" not in text else 0, 0):]
            text = re.sub(r"[ \t]*\n\s*", "\n", text).strip()
            text = hide_tokens(text)
            print(text[:BODY_LIMIT] + (" [...]" if len(text) > BODY_LIMIT else ""))
        print(f"body: {file} ({len(body)} bytes)")


def hide_tokens(text):
    return re.sub(r"([?&](?:amp;)?(?:t|token|key|sig|signature)=)[^&\"'\s]+", r"\1[hidden]", text)


def net_changes(rows):
    """Fold the journal into one net change per row, following a row whose key changed."""
    entries, truncated = {}, []
    for row in rows:
        table, before, after = row["table_name"], row["old_row"], row["new_row"]
        if row["op"] == "TRUNCATE":
            truncated.append(table)
            continue

        def key(values):
            return table, json.dumps({k: values.get(k) for k in row["pk"] or values}, sort_keys=True)

        first = before
        if before is not None:
            first = entries.pop(key(before), (before, None))[0]
        if after is not None:
            entries[key(after)] = (first, after)
        elif first is not None:
            entries[key(before)] = (first, None)
    return entries, truncated


def show(table, column, value):
    if value is not None and (HIDDEN.search(column) or (table, column) == ("app_private_setting", "value")):
        return "[hidden]"
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= VALUE_LIMIT else text[:VALUE_LIMIT] + "..."


def print_changes(rows):
    entries, truncated = net_changes(rows)
    print(f"db: {len(entries)} row{'' if len(entries) == 1 else 's'} changed"
          + (f", truncated {', '.join(truncated)}" if truncated else ""))
    for (table, key), (before, after) in list(entries.items())[:ROW_LIMIT]:
        pk = json.loads(key)
        name = " ".join(str(value) for value in pk.values()) if len(key) < 200 else "(no primary key)"
        if before is None:
            values = {k: show(table, k, v) for k, v in after.items() if v is not None and k not in pk}
            print(f"  + {table} {name} " + "{" + ", ".join(f"{k}: {v}" for k, v in values.items()) + "}")
        elif after is None:
            print(f"  - {table} {name}")
        else:
            values = {k: f"{show(table, k, before.get(k))} -> {show(table, k, after.get(k))}"
                      for k in after if before.get(k) != after.get(k)}
            print(f"  ~ {table} {name} " + ("{" + ", ".join(f"{k}: {v}" for k, v in values.items()) + "}"
                                            if values else "(written, no net change)"))
    if len(entries) > ROW_LIMIT:
        print(f"  and {len(entries) - ROW_LIMIT} more: verify sql \"SELECT * FROM moopa_verify.change_log\"")


# ---------------------------------------------------------------------------- every stack on this machine


def every_stack():
    """{name: {worktree, stale, containers, running}} for every labelled stack, whichever tool started it."""
    found = {}

    def stack(name, worktree):
        entry = found.setdefault(name, {"worktree": "", "containers": set(), "running": 0})
        entry["worktree"] = entry["worktree"] or worktree
        return entry

    form = f'{{{{.Label "{LABEL}"}}}}\t{{{{.Label "{WORKTREE}"}}}}\t'
    for line in docker("ps", "-a", "--filter", "label=" + LABEL, "--format",
                       form + "{{.Names}}\t{{.State}}").splitlines():
        name, worktree, container, state = line.split("\t")
        entry = stack(name, worktree)
        entry["containers"].add(container)
        entry["running"] += state == "running"
    networks = [line.split("\t") for line in docker(
        "network", "ls", "--filter", "label=" + LABEL, "--format", form + "{{.Name}}").splitlines()]
    for name, worktree, _ in networks:
        stack(name, worktree)
    for network in inspect_networks([network for _, _, network in networks]):
        found[network["Labels"][LABEL]]["containers"] |= {
            member["Name"] for member in (network["Containers"] or {}).values()}
    for file in ROOT.glob("*/state.json"):  # Containers can be gone while the private folder is left.
        with suppress(FileNotFoundError):  # Removed since it was listed.
            stack("moopa-verify-" + file.parent.name, json.loads(file.read_text()).get("worktree", ""))
    for entry in found.values():
        entry["stale"] = bool(entry["worktree"]) and is_gone(entry["worktree"])
    return found


def is_gone(folder):
    # A folder that can't be read may still be in use.
    try:
        os.stat(folder)
        return False
    except FileNotFoundError:
        return True
    except OSError:
        return False


def list_stacks():
    stacks = every_stack()
    for name, entry in sorted(stacks.items()):
        parts = [container.removeprefix(name + "-") for container in sorted(entry["containers"])]
        print(f"{name}  {entry['running']}/{len(parts)} running  "
              + ("STALE  " if entry["stale"] else "")
              + (entry["worktree"] or "(started by disposable.py)") + "  " + ", ".join(parts))
    if not stacks:
        print("No verification stacks.")


def stack_named(name, stacks):
    name = "moopa-verify-" + name.removeprefix("moopa-verify-")
    if name not in stacks:
        raise Problem(f"There is no stack {name}. See verify list.")
    if not stacks[name]["worktree"]:
        raise Problem(f"{name} was started by disposable.py. Remove it with that: disposable.py down "
                      f"{name.removeprefix('moopa-verify-')} --remove")
    return Stack(name.removeprefix("moopa-verify-"), stacks[name]["worktree"])


def take_down(args):
    if args.name and args.stale:
        raise Problem("Name a stack or use --stale, not both.")
    if not args.name and not args.stale:
        worktree = find_worktree()
        with locked(worktree):
            stack = Stack(run_name(worktree), worktree)
            if stack.name in every_stack():
                stack.down()
                print("Removed " + stack.name)
            else:
                print("This worktree has no stack.")
        return 0
    stacks = every_stack()
    chosen = ([stack_named(args.name, stacks)] if args.name else
              [stack_named(name, stacks) for name, entry in sorted(stacks.items()) if entry["stale"]])
    if not chosen:
        print("No stale stacks.")
    refused = 0
    for stack in chosen:
        try:
            if not args.yes:
                stack.owned()
                print(f"Would remove {stack.name} ({stack.worktree}). Add --yes to remove it.")
            elif is_gone(stack.worktree):
                stack.down()
                print("Removed " + stack.name)
            else:
                with locked(stack.worktree):
                    stack.down()
                print("Removed " + stack.name)
        except Problem as problem:
            refused = 1
            print(problem, file=sys.stderr)
    return refused


# ---------------------------------------------------------------------------- the command line


def provenance(stack):
    def commit(folder):
        changed = len((git(folder, "status", "--porcelain") or "").splitlines())
        return f"{git(folder, 'rev-parse', '--short=12', 'HEAD') or 'no commit'}, " + (
            f"{changed} uncommitted change{'' if changed == 1 else 's'}" if changed else "clean")

    framework = stack.code / "moopa"
    settings = stack.state["settings"]
    print(f"project   {commit(stack.worktree)}")
    print(f"moopa     {commit(framework) if (framework / '.git').exists() else 'not a submodule checkout'}")
    print(f"database  {settings['database_image']}, "
          + (settings["fixture"] or "no fixture") + (" (--empty)" if stack.state["empty"] else ""))
    print("actors    " + ", ".join(f"{name} ({person['app']})" for name, person in settings["cast"].items()))
    for app in settings["apps"]:
        print(f"{app:<9} http://{app}.localhost:{stack.state['port']}/")


def parse(argv):
    parser = argparse.ArgumentParser(prog="verify", description="Check working-tree changes against this "
                                     "worktree's own disposable stack.")
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", help="start or reuse this worktree's stack")
    up.add_argument("--rebuild", action="store_true", help="build the image without Docker's cache and start afresh")
    up.add_argument("--empty", action="store_true", help="skip the project's fixture")
    up.add_argument("--subnet", metavar="CIDR", help="a private range for the stack's network")
    attempt = commands.add_parser("try", help="send one request and print the answer and the rows it changed")
    attempt.add_argument("path")
    attempt.add_argument("endpoint", nargs="?")
    attempt.add_argument("--as", dest="actor", required=True, metavar="ACTOR", help="an actor in the cast, or anon")
    attempt.add_argument("--app", help="default: the actor's own")
    body = attempt.add_mutually_exclusive_group()
    body.add_argument("--data", metavar="JSON", help="a JSON body, or - to read it from standard input")
    body.add_argument("--form", action="append", metavar="K=V", help="a form field; repeat for more")
    attempt.add_argument("--reset", action="store_true", help="restore the seed first")
    attempt.add_argument("--no-diff", action="store_true", help="don't print the rows changed")
    look = commands.add_parser("look", help="open a page in a browser and print what went wrong on it")
    look.add_argument("path")
    look.add_argument("--as", dest="actor", required=True, metavar="ACTOR", help="an actor in the cast, or anon")
    look.add_argument("--app", help="default: the actor's own")
    look.add_argument("--width", type=int, choices=(390, 1280), default=1280)
    look.add_argument("--close", action="store_true", help="close the browser afterwards")
    commands.add_parser("reset", help="put the database back to its seed")
    commands.add_parser("reseed", help="rebuild the database from the table definitions and the fixture")
    commands.add_parser("init", help="re-initialise every app and check the schema")
    sql = commands.add_parser("sql", help="run SQL in this worktree's verification database")
    sql.add_argument("query", nargs="?", help="default: standard input")
    logs = commands.add_parser("logs", help="print the engine's log")
    logs.add_argument("--tail", type=int, default=100, metavar="N")
    commands.add_parser("list", help="list every verification stack on this machine")
    down = commands.add_parser("down", help="remove this worktree's stack, or a named or stale one")
    down.add_argument("name", nargs="?")
    down.add_argument("--stale", action="store_true", help="stacks whose worktree is gone")
    down.add_argument("--yes", action="store_true", help="remove what --stale or a name lists")
    return parser.parse_args(argv)


def json_body(text):
    try:
        return json.loads(sys.stdin.read() if text == "-" else text)
    except ValueError:
        raise Problem("--data isn't valid JSON.") from None


def form_body(fields):
    if any("=" not in field for field in fields):
        raise Problem("Write each --form field as name=value.")
    return [tuple(field.split("=", 1)) for field in fields]


def run(args):
    check_machine()
    if args.command == "list":
        return list_stacks()
    if args.command == "down":
        return take_down(args)
    worktree = find_worktree()
    if args.command == "logs":
        stack = Stack(run_name(worktree), worktree)
        stack.require_running()
        return print(stack.log(args.tail), end="")
    with locked(worktree):
        stack, started = Stack(run_name(worktree), worktree), time.monotonic()
        if args.command == "up":
            reused = stack.up(rebuild=args.rebuild, empty=args.empty, subnet=args.subnet)
            print(f"{'Reused' if reused else 'Started'} {stack.name} in {time.monotonic() - started:.1f}s")
            return provenance(stack)
        if args.command == "try":
            return stack.attempt(args.path, args.endpoint, actor=args.actor, app=args.app,
                                 obj=json_body(args.data) if args.data is not None else None,
                                 form=form_body(args.form) if args.form else None,
                                 reset=args.reset, diff=not args.no_diff)
        if args.command == "look":
            return stack.look(args.path, actor=args.actor, app=args.app, width=args.width, close=args.close)
        stack.require_running()
        if args.command == "sql":
            query = args.query if args.query is not None else sys.stdin.read()
            return subprocess.run(["docker", "exec", "-i", stack._container("db"), "psql", "-X", "-v",
                                   "ON_ERROR_STOP=1", "-U", "postgres", "-d", "verification"],
                                  input=query.encode()).returncode
        stack.settings = read_settings(worktree)
        if args.command == "reseed":
            stack.reseed(stack.scan())
        elif not stack.sync():
            if args.command == "init":
                stack.start_apps(reload=True)
            else:
                stack.reset()
        print(f"{args.command} finished in {time.monotonic() - started:.1f}s")


def main():
    try:
        return run(parse(sys.argv[1:])) or 0
    except (RuntimeError, ValueError) as problem:
        print(f"verify: {problem}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
