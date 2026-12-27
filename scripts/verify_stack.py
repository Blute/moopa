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
import posixpath
from pathlib import Path, PurePosixPath
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request

from disposable import LABEL, ROOT, Run, Session, command, docker, hub_env

WORKTREE = LABEL + ".worktree"
GATEWAY_IMAGE = "caddy:2-alpine"
DATABASE_IMAGE = "postgres:18"
KEYS = ("gateway", "hub", "db")
# A stack made by another revision of this file is rebuilt, never guessed at.
TOOL = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
ENGINE_UID = 65532
BODY_LIMIT, ROW_LIMIT, VALUE_LIMIT = 4000, 40, 80
# What an edit needs before the next request can see it, from least to most.
NOTHING, INIT, RESTART, RESEED = range(4)
DEFAULTS = {
    "database_image": DATABASE_IMAGE, "fixture": None, "fixture_setting": None, "apps": ["hub"],
    "cast": {"admin": {"app": "hub", "email": "admin@example.com"}},
}
# Names that hold credentials or a session. Their values, even synthetic ones, are never printed.
CREDENTIAL = (r"token|secret(?!ar)|passw(?:or)?d|passphrase|cookie|credential|device_?id|cfid|"
              r"(?:api|private|access|signing|deploy|init)[_-]?key")
HIDDEN = re.compile(CREDENTIAL + r"|(^|_)(auth|authorization|otp|(session|cgi|request|form)_scope)$", re.I)
CREDENTIAL_TEXT = [(re.compile(pattern, re.I | re.S), shown) for pattern, shown in (
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", "[hidden]"),
    (r"\beyJ[\w-]+\.[\w-]+\.[\w-]*", "[hidden]"),
    (r"\b(bearer\s+)[\w.~+/=-]{8,}", r"\1[hidden]"),
    (r"(\b(?:set-)?cookie|\bauthorization)(\s*:\s*)[^\r\n]+", r"\1\2[hidden]"),
    (r"(://)[^/\s:@]+:[^/\s@]+@", r"\1[hidden]@"),
    (r"([?&](?:amp;)?(?:t|key|sig|signature|deploy|[\w-]*(?:" + CREDENTIAL + r")[\w-]*)=)[^&\"'\s<>]+", r"\1[hidden]"),
    # name=value, name: value and "name": "value", but not a parser's "unexpected token: x"
    (r"((?<!unexpected )\b[\w.-]*(?:" + CREDENTIAL + r")[\w.-]*\\*[\"']?\s*[:=]\s*)"
     r"(?!\[hidden\])(?:\\+\"[^\"]*\"|\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|[^\s\"',;&<>{}\[\]]+)", r"\1[hidden]"),
)]
FIELD = re.compile(r"<(?:input|meta|button|option)\b[^>]*>", re.I)

# Run in the page. The document, or the shell that scrolls Moopa's pages, may be wider than it shows; then the
# outermost elements that stick out of it, leaving out what a scroller of the page's own holds.
PAGE = """JSON.stringify((() => {
    const name = e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + [...e.classList].map(c => '.' + c).join('');
    const boxes = [document.documentElement, ...document.querySelectorAll('.moo-shell-content')];
    const extra = Math.max(0, ...boxes.map(b => b.scrollHeight - b.clientHeight));
    const missingCSS = [...document.querySelectorAll('link[rel~="stylesheet"]')].some(link =>
        !link.disabled && (!link.media || matchMedia(link.media).matches) && !link.sheet);
    const fonts = [...document.fonts].some(face => ['loading', 'error'].includes(face.status));
    return { url: location.href, title: document.title, width: innerWidth, height: innerHeight,
        extra, missingCSS, fonts, loading: document.readyState === 'loading',
        boxes: boxes.filter(b => b.scrollWidth > b.clientWidth + 1).map(b => {
        const edge = b.getBoundingClientRect().left + b.clientLeft + b.clientWidth + 1;
        const held = e => { for (let p = e.parentElement; p && p !== b; p = p.parentElement)
            if (getComputedStyle(p).overflowX !== 'visible') return true; return false; };
        const out = [...b.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > edge && !held(e));
        return { name: name(b), width: b.clientWidth, scroll: b.scrollWidth,
                 wide: out.filter(e => !out.includes(e.parentElement)).slice(0, 5).map(name) };
    }) };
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
        -- Triggers fire in order of name: before a project's own, whose changes to the same row then follow this one.
        EXECUTE format('CREATE TRIGGER "0_moopa_verify_rows" AFTER INSERT OR UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION moopa_verify.record(%s)', t.name, coalesce(t.pk, ''));
        EXECUTE format('CREATE TRIGGER "0_moopa_verify_truncate" AFTER TRUNCATE ON %s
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
    if not path.resolve().is_relative_to(worktree):
        raise Problem("config/verification.json leads outside the project.")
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


def is_environment_file(name):
    name = name.lower()
    return ((name in (".env", ".envrc") or name.startswith(".env.") or name.endswith(".env"))
            and not re.search(r"\.(example|sample|template|dist)\b", name))


def read_ignore(worktree):
    """The build's ignore rules as [(excludes, pattern)]. A Dockerfile's own ignore file replaces the usual one."""
    file = next((file for file in (worktree / "Dockerfile.dockerignore", worktree / ".dockerignore")
                 if file.exists()), None)
    rules = []
    for line in file.read_text(encoding="utf-8-sig").splitlines() if file else []:
        text = "" if line.startswith("#") else line.strip()
        excludes = not text.startswith("!")
        text = posixpath.normpath(text.lstrip("!").strip() or ".").lstrip("/")
        if text in ("", "."):
            continue
        pattern = ""
        for part in re.findall(r"\*\*/?|\\.|\[[^\]]*\]|.", text):
            pattern += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part) or (
                part if part[0] == "[" and len(part) > 2 else re.escape(part[-1]))
        rules.append((excludes, re.compile(pattern + r"(?:/.*)?", re.S)))
    return rules


def check_context(worktree):
    """Refuse to build while Docker would be sent an environment file, wherever it is."""
    rules = read_ignore(worktree)

    def ignored(path):
        return next((excludes for excludes, pattern in reversed(rules) if pattern.fullmatch(path)), False)

    prune = all(excludes for excludes, _ in rules)
    for folder, folders, names in os.walk(worktree):
        here = Path(folder).relative_to(worktree)
        folders[:] = [name for name in folders if not (prune and ignored((here / name).as_posix()))]
        for name in names:
            path = (here / name).as_posix()
            if is_environment_file(name) and not ignored(path):
                raise Problem(f"Refusing to build: Docker would be sent {path}. Exclude this path in "
                              + ("Dockerfile.dockerignore, which replaces .dockerignore."
                                 if (worktree / "Dockerfile.dockerignore").exists() else ".dockerignore."))


def check_link(path, inside, why):
    target = Path(os.path.realpath(path))
    if os.path.isabs(os.readlink(path)) or not target.exists() or not target.is_relative_to(inside):
        raise Problem(f"{path} is a link that is broken, absolute or leads outside {inside}. {why}")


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


def reason(paths):
    """Why the database is rebuilt, by the kind of file that changed."""
    kinds = {}
    for path in paths:
        parts = PurePosixPath(path).parts
        kinds.setdefault("SQL" if path.endswith(".sql") else "table definitions" if any(
            part.startswith("tables") for part in parts) else "routes added or removed", []).append(path)
    return "; ".join(f"{kind}: {', '.join(names[:3])}" + (f" and {len(names) - 3} more" if len(names) > 3 else "")
                     for kind, names in kinds.items())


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


def read_jar(path):
    """Cookies as a browser would send them: it treats http://*.localhost as trustworthy, Secure ones included."""
    jar = LWPCookieJar(str(path) if path else None, policy=DefaultCookiePolicy(secure_protocols=("http", "https")))
    if path and path.exists():
        jar.load(ignore_discard=True, ignore_expires=True)
    return jar


class Visitor(Session):
    """A Session that talks to one app through the stack's gateway, as a browser on this machine would."""

    def __init__(self, stack, app, jar=None, timeout=300):
        self.port = stack.state["port"]
        self.host = f"{app}.localhost:{self.port}"
        self.origin = "http://" + self.host
        self.cookies = read_jar(jar)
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
        self.method = "GET" if data is None else "POST"
        try:
            connection.request(self.method, path,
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
            self.state = state if state.get("tool") == TOOL else {
                # Browser cleanup can save state before a rebuild finishes. Preserve the ownership check.
                "worktree": state.get("worktree"), "browsers": state.get("browsers", {})}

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
            network, _, identity = docker(
                "network", "inspect", "-f", f'{{{{.Id}}}} {{{{.Internal}}}} {{{{index .Labels "{LABEL}"}}}} '
                f'{{{{index .Labels "{WORKTREE}"}}}}', self.name).partition(" ")
            if identity != f"true {self.name} {self.worktree}":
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
        labels = found["Config"]["Labels"]
        if (labels.get(LABEL), labels.get(WORKTREE)) != (self.name, str(self.worktree)) or (
                not attached - {""} <= allowed):
            raise Problem(f"The container {self.name}-{key} isn't this stack's. Inspect it before going on.")

    def check_owner(self):
        """Refuse, before anything is changed, when something else has this stack's names or folder."""
        quiet(self._network)
        for key in KEYS:
            quiet(self._container, key)
        label = quiet(docker, "image", "inspect", "-f", f'{{{{index .Config.Labels "{LABEL}"}}}}', self.tag)
        if label not in (None, self.name):
            raise Problem(f"The image {self.tag} isn't this stack's. Inspect it before going on.")
        self.check_folder()

    def check_folder(self):
        if not os.path.lexists(self.path):
            return
        owner = None
        if self.path.is_dir() and not self.path.is_symlink():
            with suppress(OSError, ValueError):
                owner = json.loads((self.path / "state.json").read_text()).get("worktree")
            if not set(os.listdir(self.path)) - {"state.new"}:  # Interrupted before it was first saved.
                owner = str(self.worktree)
        if owner != str(self.worktree):
            raise Problem(f"{self.path} isn't this stack's. Inspect it before going on.")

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
            SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity WHERE datname = '{source}';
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
            # The engine can read the whole mount, including folders omitted from change tracking.
            track = not {".git", "node_modules"}.intersection(here.relative_to(self.code).parts)
            if here.is_relative_to(framework):
                track = track and here.relative_to(framework).parts[:1] not in (("scripts",), ("docs",), (".agents",))
            for name in names + folders:
                path = here / name
                info = path.lstat()
                if is_environment_file(name):
                    raise Problem(f"Refusing to mount {path.relative_to(self.worktree)}: "
                                  "move environment files out of ./code.")
                if path.is_symlink():
                    check_link(path, self.code, "The engine sees only ./code.")
                    continue
                public = 0o005 if name in folders else 0o004
                if not os.access(path, os.R_OK) or everyone and info.st_mode & public != public:
                    raise Unreadable(f"The engine can't read {path.relative_to(self.worktree)} "
                                     f"(as user {ENGINE_UID}). Fix its permissions, or run verify up again.")
            if not track:
                continue
            for name in names:
                path = here / name
                if path.suffix in (".cfc", ".json") or path == framework / "config/init/cloudflare.sql":
                    files[str(path.relative_to(self.worktree))] = path
        sql = self.worktree / "config/sql"
        if not sql.resolve().is_relative_to(self.worktree):
            raise Problem("config/sql leads outside the project. Only the project's own SQL is run.")
        for path in [*sql.rglob("*.sql"),
                     *([self.worktree / self.settings["fixture"]] if self.settings["fixture"] else [])]:
            if path.is_symlink():
                check_link(path, self.worktree, "Only the project's own SQL is run.")
            files[str(path.relative_to(self.worktree))] = path
        result = {}
        for name, path in files.items():
            info = path.stat()
            stamp = [info.st_mtime_ns, info.st_size]
            old = before.get(name)
            if path.is_symlink():
                # Retargeting can preserve both size and mtime, even for different contents.
                digest = hashlib.sha256(os.fsencode(os.readlink(path)) + b"\0" + path.read_bytes())
                result[name] = [*stamp, digest.hexdigest()]
            else:
                result[name] = old if old and old[:2] == stamp else [
                    *stamp, hashlib.sha256(path.read_bytes()).hexdigest()]
        return result

    def configure(self):
        """Read the project's settings, which can't change what only verify up can change."""
        self.settings = read_settings(self.worktree)
        self.settings, had = self.wanted(), self.state["settings"]
        if any(self.settings[key] != had[key] for key in ("apps", "database_image")):
            raise Problem("config/verification.json changed the apps or the database image. Run verify up.")
        return had

    def refresh(self, level):
        """Restart or re-initialise every app. Until all of them have, the next command does it again, even if
        the edit that asked for it is taken back: some apps may be running it."""
        self.save_state(pending=level)
        if level == RESTART:
            self.restart()
        self.start_apps(reload=level == INIT)
        self.save_state(pending=NOTHING)

    def sync(self, reset=False):
        """Bring the running stack in line with the working tree, doing no more than the edits need. A reset puts
        the seed back before the apps are re-initialised, as they can't be on a database that has drifted."""
        had = self.configure()
        files, before = self.scan(), self.state["files"]
        changed = [name for name in sorted(files.keys() | before.keys())
                   if files.get(name, [0])[-1] != before.get(name, [0])[-1]]
        level = max([needs(name, name in before, name in files) for name in changed], default=NOTHING)
        if level != NOTHING:
            self.save_state(edited=True)
        level = max(level, self.state["pending"])
        if self.settings != had or self.state["phase"] == "seeding":
            level = RESEED
        if changed:
            time.sleep(.05)  # The engine's development mode can miss a file written an instant ago.
        if level == RESEED:
            why = reason([name for name in changed if needs(name, name in before, name in files) == RESEED])
            if self.state["phase"] == "seeding":
                why = "no finished seed"
            print(f"Reseeding the verification database: {why or 'config/verification.json'}", flush=True)
            self.reseed(files)
        else:
            if reset or self.state["phase"] == "restoring":
                self.save_state(pending=level)
                if level == RESTART:
                    self.restart()
                self.reset()
            elif level != NOTHING:
                self.refresh(level)
                print("Re-initialised " + ", ".join(self.settings["apps"]), flush=True)
            self.save_state(files=files)
        return reset or level == RESEED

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
        return self.hide(result.stdout.decode(errors="replace"))

    def hide(self, text):
        """Text without anything that is, or is named as, a credential."""
        return hide_credentials(self.hide_own(text))

    def hide_own(self, text):
        """Text without this stack's own keys and session cookies, wherever they turn up."""
        known = [self.state["env"][name] for name in (
            "PROJECT_DSN_PASSWORD", "DEPLOY_KEY", "CLOUDFLARE_ASSETS_SIGNING_KEY_B64")]
        for jar in (self.path / "cookies").glob("*"):
            known += [cookie.value for cookie in read_jar(jar)]
        for value in known:
            if value and len(value) >= 16:
                text = text.replace(value, "[hidden]")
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
        self.save_state(phase="ready", files=files, edited=False, pending=NOTHING, settings=self.settings)
        self.recover_browsers()

    def reset(self):
        self.save_state(phase="restoring")
        self.copy_database("seed", "verification")
        shutil.rmtree(self.path / "cookies", ignore_errors=True)
        shutil.copytree(self.path / "seed-cookies", self.path / "cookies")
        # Routes and endpoints registered since the seed was made aren't in it: the apps register them again.
        self.start_apps(reload=self.state["edited"] or self.state["pending"] != NOTHING)
        self.save_state(phase="ready", pending=NOTHING)
        self.recover_browsers()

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
        # The local engine's own builder. It alone knows Dockerfile.dockerignore, and there is no fallback.
        builder = quiet(docker, "buildx", "inspect", os.environ["BUILDX_BUILDER"]) or ""
        if not re.search(r"^Driver:\s+docker$", builder, re.M):
            raise Problem("Docker's own local builder isn't available. verify needs Docker Buildx and builds nowhere else.")
        check_context(self.worktree)
        print("Building the project's image", flush=True)
        result = subprocess.run(["docker", "build", "--file", str(self.worktree / "Dockerfile"),
                                 "--tag", self.tag, "--label", LABEL + "=" + self.name,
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
                if quiet(self._container, "gateway"):
                    docker("rm", "-fv", self.ids.pop("gateway"))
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
        self.check_owner()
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
                self.save_state(pending=max(INIT, self.state["pending"]))
                docker("rm", "-fv", self._container("hub"))
                del self.ids["hub"]
                self.start_hub(image)
                self.wait()
            self.sync()
        else:
            user = self.state["user"]
            self.remove()
            password, key = secrets.token_hex(32), secrets.token_hex(32)
            self.save_state(worktree=str(self.worktree), user=user, empty=empty, settings=self.settings,
                            pending=NOTHING)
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
        self.check_folder()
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
        for session in list(self.state.get("browsers", {})):
            self.close_browser(session)
        for cid in ours.values():
            docker("rm", "-fv", cid)
        if quiet(self._network):
            docker("network", "rm", self._network())
        if self.path.is_dir():  # check_folder() has seen that it is this stack's, and no link.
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
        return self.sign_in(actor, app)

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
        self.sync(reset)
        app = self.choose(actor, app)
        visitor = self.visitor(actor, app)
        if endpoint:
            path += ("&" if "?" in path else "?") + urlencode({"X-Endpoint": endpoint})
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
        self.report(visitor, actor, app, path, status, body, elapsed)
        if status == 500:
            print(self.hide(f"error: {failure['message']}\n  at {failure['line']}") if failure and failure["message"]
                  else "The engine's last logged error: " + self.last_error())
        signed_out = actor != "anon" and is_login(visitor.redirect, status) and not is_login(path)
        if signed_out:
            print(f"NOT CHECKED as {actor}: the app asked them to sign in, so their session has ended. "
                  "verify reset puts it back.")
        if diff:
            print(self.hide_own(describe_changes(changes)))
        return 1 if status >= 500 or signed_out else 0

    # -------------------------------------------------------------- one page in a browser

    def agent_browser(self, session, *args, steps=None):
        """agent-browser's JSON answer, or None. It gets none of the caller's own browser or proxy settings, and
        steps go in on standard input, as they carry an actor's cookies."""
        env = {name: value for name, value in os.environ.items() if name.startswith(("LC_", "XDG_")) or name in (
            "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "DISPLAY", "WAYLAND_DISPLAY",
            "AGENT_BROWSER_EXECUTABLE_PATH")}
        try:
            result = subprocess.run(
                ["agent-browser", "--config", str(self.browser_settings(session)), "--json", *args],
                input=json.dumps(steps) if steps else None, text=True, capture_output=True, env=env, timeout=90)
            return json.loads(result.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    def browser_settings(self, session, limits=None):
        """The settings file for every command to a session, also after look: a command without it would start the
        browser again without its limits."""
        folder = self.path / "browsers"
        folder.mkdir(mode=0o700, exist_ok=True)
        file = folder / f"{(session or '-').removeprefix(self.name + '-')}.json"
        if limits or not file.exists():
            file.write_text(json.dumps(({"session": session} if session else {}) | (limits or {})))
        return file

    def in_browser(self, session, steps):
        answers = self.agent_browser(session, "batch", steps=steps)
        if not isinstance(answers, list) or len(answers) != len(steps):
            raise Problem("INCONCLUSIVE: agent-browser didn't answer in time. Check it with agent-browser doctor.")
        for step, answer in zip(steps, answers):
            if step[0] == "cookies" and not answer.get("success"):
                raise Problem("INCONCLUSIVE: the browser didn't take the actor's session.")
        return answers

    def cookie_steps(self, visitor):
        steps = [["cookies", "clear"]]
        for cookie in visitor.cookies:
            extra = {name.lower(): value for name, value in cookie._rest.items()}
            steps.append(["cookies", "set", cookie.name, cookie.value, "--url", visitor.origin, "--path", cookie.path,
                          *(["--secure"] if cookie.secure else []), *(["--httpOnly"] if "httponly" in extra else []),
                          *(["--sameSite", extra["samesite"]] if extra.get("samesite") else []),
                          *(["--expires", str(cookie.expires)] if cookie.expires else [])])
        return steps

    def open_browsers(self):
        """The names of the sessions open now, or None when agent-browser's list can't be read."""
        listed = self.agent_browser(None, "session", "list")
        try:
            return set(listed["data"]["sessions"])
        except (KeyError, TypeError):
            return None

    def stop_browser(self, session):
        # Closing a session that isn't open starts one, and one that is still closing refuses the next command.
        if session in (self.open_browsers() or {session}):
            self.agent_browser(session, "close")
        deadline = time.monotonic() + 5
        while session in (self.open_browsers() or ()) and time.monotonic() < deadline:
            time.sleep(.05)

    def browser_name(self, app, actor):
        # Both names can contain hyphens. Prefix the app length to keep the boundary unambiguous.
        return f"{self.name}-{len(app)}-{app}-{actor}"

    def close_browser(self, session):
        """Close a browser look opened: one recorded under exactly the name this stack gives it."""
        browsers = self.state.get("browsers", {})
        if session not in browsers:
            return
        app, actor = browsers[session]
        # Also retire sessions recorded before the naming change.
        if session in (self.browser_name(app, actor), f"{self.name}-{app}-{actor}"):
            self.stop_browser(session)
            self.save_state(browsers={name: who for name, who in browsers.items() if name != session})

    def recover_browsers(self):
        """Give each open browser its actor's session in the database as it now is. The one it had may have been
        made since the seed, and is then gone."""
        browsers = self.state.get("browsers", {})
        if not browsers:
            return
        running = self.open_browsers()
        if running is None:
            return print("Couldn't tell which browsers are open. Run look again to sign one in.")
        for session, (app, actor) in browsers.items():
            if session not in running:
                self.close_browser(session)
            elif actor != "anon":
                try:
                    self.in_browser(session, self.cookie_steps(self.visitor(actor, self.choose(actor, app))))
                except Problem as problem:
                    self.close_browser(session)
                    print(f"Closed the browser of {actor} on {app}: {problem}")

    def look(self, path, *, actor, app, width, close, expect_refusal=None):
        if not shutil.which("agent-browser"):
            raise Problem("look needs agent-browser: npm install -g agent-browser && agent-browser install")
        self.require_running()
        current = path is None
        if current:
            # A sync could reset the database or replace the session underneath the open page.
            self.settings = self.state["settings"]
        else:
            self.sync()
        app = self.choose(actor, app)
        session = self.browser_name(app, actor)
        start = []
        if current:
            if (self.state.get("browsers", {}).get(session) != [app, actor]
                    or session not in (self.open_browsers() or set())):
                raise Problem("INCONCLUSIVE: no open browser for that app and actor. Run look with a path first.")
        else:
            visitor = self.visitor(actor, app)
            address = visitor.origin + visitor.encode(path)
            start = [["set", "viewport", str(width), "844"],
                     *self.cookie_steps(visitor), ["open", address],
                     ["wait", "--load", "networkidle", "--timeout", "10000"]]
            self.save_state(browsers=self.state.get("browsers", {}) | {session: [app, actor]})
        try:
            self.browser_settings(session, {
                "proxy": f"http://127.0.0.1:{self.state['port']}", "proxyBypass": "<-loopback>",
                "allowedDomains": [f"{app}.localhost" for app in self.settings["apps"]]})
            if not current:
                self.stop_browser(session)
            return self.inspect_page(session, start, actor, app, path, close, expect_refusal)
        finally:
            if close:
                self.close_browser(session)

    def inspect_page(self, session, start, actor, app, path, close, expect_refusal):
        # Keep successive observations separate, including two states at the same width.
        picture = self.path / f"{session}-{time.time_ns()}.png"
        answers = self.in_browser(session, [
            *start, ["eval", PAGE], ["screenshot", str(picture)], ["console"], ["errors"], ["network", "requests"]])
        page, _, console, errors, network = answers[-5:]
        for answer in answers:
            if not answer["success"] and answer["command"][0] != "wait":
                raise Problem(f"INCONCLUSIVE: the browser couldn't {answer['command'][0]} the page: "
                              + self.hide(str(answer.get("error")))[:300])
        page = json.loads(page["result"]["result"])
        url = urlsplit(page["url"])
        if url.scheme != "http" or url.netloc != f"{app}.localhost:{self.state['port']}":
            raise Problem("INCONCLUSIVE: browser is not on the requested app.")
        width = page["width"]
        requests = network["result"]["requests"]
        missing_refusal = False
        if expect_refusal:
            # Network history spans the visit. Only the last call to this endpoint on
            # the current page can satisfy the expectation. Keep every other failure.
            match = None
            for request in reversed(requests):
                target = urlsplit(request["url"])
                if (target[:3] == url[:3] and request["method"] in ("GET", "POST")
                        and parse_qs(target.query).get("X-Endpoint") == [expect_refusal]):
                    match = request
                    break
            headers = (match or {}).get("responseHeaders") or {}
            if match and match.get("status") == 409 and any(
                    k.lower() == "x-refusal" and v == "true" for k, v in headers.items()):
                print("  Expected marked refusal (409). Check the message and resulting state.")
                requests = [r for r in requests if r is not match]
            else:
                missing_refusal = True
        problems, outside = self.failed_requests(requests)
        if missing_refusal:
            problems.append("Expected a marked 409 from the specified endpoint on this page.")
        problems = ["console: " + message["text"] for message in console["result"]["messages"]
                    if message["type"] == "error"] + [
                    "page error: " + error["text"] for error in errors["result"]["errors"]] + problems
        problems += [f"scrolls sideways: {box['scroll']}px of content in {box['width']}px of {box['name']}"
                     + (f", from {', '.join(box['wide'])}" if box["wide"] else "") for box in page["boxes"]]
        unsure = []
        if actor != "anon" and is_login(url.path) and not is_login(path or ""):
            unsure.append(f"the app asked {actor} to sign in, so this isn't the page they would see")
        if page["loading"]:
            unsure.append("the document is still loading")
        if start and not answers[len(start) - 1]["success"]:
            unsure.append("the page was still loading after 10 seconds")
        print(f"{actor} on {app} at {width}px: {self.hide(page['url'])} \"{self.hide(page['title'])}\"")
        for reason in unsure:
            print("  INCONCLUSIVE: " + reason)
        for problem in problems:
            print("  " + self.hide(problem)[:500])
        if outside or page["missingCSS"] or page["fonts"]:
            reasons = [label for present, label in (
                (outside, "outside requests failed"), (page["missingCSS"], "stylesheet unavailable"),
                (page["fonts"], "font loading or failed")) if present]
            print("  UNVERIFIED (assets): " + ", ".join(reasons))
            if outside:
                print("Not loaded from outside the stack: " + self.hide(", ".join(sorted(outside))))
        elif not problems and not unsure:
            print("  no console errors, page errors, failed requests or sideways scrolling")
        os.chmod(picture, 0o600)
        print(f"screenshot: {picture}")
        if start and page["extra"] > 1 and not unsure:
            self.overview(session, page, picture)
        if not close:
            print(f"Still open: agent-browser --config {shlex.quote(str(self.browser_settings(session)))} snapshot -i")
        return 1 if problems or unsure else 0

    def overview(self, session, page, picture):
        # Full-page capture alone misses the shell's nested scroller. Keep the original
        # viewport as primary evidence since height-sensitive layouts may change here.
        overview = picture.with_suffix(".overview.png")
        height = min(4096, page["height"] + page["extra"])
        viewport = ["set", "viewport", str(page["width"])]
        try:
            resized, measured, shot = self.in_browser(session, [
                [*viewport, str(height)], ["eval", PAGE], ["screenshot", str(overview)]])
            if not all(answer["success"] for answer in (resized, measured, shot)):
                raise Problem("INCONCLUSIVE: could not capture the taller overview.")
            os.chmod(overview, 0o600)
            print(f"overview ({height}px tall): {overview}")
            if json.loads(measured["result"]["result"])["extra"] > 1:
                print("  More content below the overview. Scroll to the change and use look --current.")
        finally:
            restored, = self.in_browser(session, [[*viewport, str(page["height"])]])
            if not restored["success"]:
                raise Problem("INCONCLUSIVE: could not restore the original viewport.")

    def failed_requests(self, requests):
        """What the page asked for and didn't get, as (problems, hosts outside the stack)."""
        ours = {f"{app}.localhost:{self.state['port']}" for app in self.settings["apps"]}
        problems, outside = [], set()
        last = {request.get("requestId"): number for number, request in enumerate(requests)}
        for number, request in enumerate(requests):
            parts, status = urlsplit(request["url"]), request.get("status")
            if not status and last[request.get("requestId")] != number:
                status = 302  # Its answer sent the browser on to the next one with the same id.
            what = f"{request['method']} {request['url']}"
            if parts.scheme not in ("http", "https", "ws", "wss"):
                continue
            if parts.path == "/favicon.ico" and status == 404:
                continue  # Browsers ask for it whether or not the page has one.
            if parts.netloc in ours and parts.scheme in ("http", "ws"):
                if not status or status >= 400:
                    problems.append(f"HTTP {status}: {what}" if status else f"no answer: {what}")
            elif re.search(r"(^|\.)localhost$|^127\.|^::1$", parts.hostname or ""):
                problems.append(f"wrong address, not one of this stack's apps: {what}")
            elif not status or status >= 400:
                outside.add(parts.hostname or "(unknown host)")
        return problems, outside

    def report(self, visitor, actor, app, path, status, body, elapsed):
        kind = visitor.headers.get("Content-Type", "").partition(";")[0]
        # Moopa runs the endpoint a request names, or else the one named after its method.
        endpoint = parse_qs(urlsplit(path).query).get("X-Endpoint", [visitor.method.lower()])[0]
        print(f"{actor} on {app}: {visitor.method} {self.hide(path.partition('?')[0])}, endpoint {endpoint}: "
              f"HTTP {status} {kind} ({elapsed * 1000:.0f} ms)")
        if visitor.headers.get("X-Refusal"):
            print("X-Refusal: " + self.hide(visitor.headers["X-Refusal"]))
        if visitor.location:
            print("Location: " + self.hide(visitor.location))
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
            try:
                text = self.hide_own(compact(mask(json.loads(text))))
            except ValueError:
                text = self.hide(text)
            print(text[:BODY_LIMIT] + (" [...]" if len(text) > BODY_LIMIT else ""))
        print(f"body: {file} ({len(body)} bytes)")


def is_login(path, status=None):
    return status == 401 or path.partition("?")[0].rstrip("/") == "/login"


def hide_credentials(text):
    for pattern, shown in CREDENTIAL_TEXT:
        text = pattern.sub(shown, text)

    def field(match):  # A form field or meta tag whose name says what its value is
        tag = match[0]
        name = re.search(r"\b(?:name|id)\s*=\s*[\"']?([^\"'\s>]+)", tag, re.I)
        return re.sub(r"(\b(?:value|content)\s*=\s*)(\"[^\"]*\"|'[^']*'|[^\s>]+)", r"\1[hidden]", tag, flags=re.I) if (
            name and HIDDEN.search(name[1])) else tag

    return FIELD.sub(field, text)


def mask(value, name=""):
    """A value as it may be printed: everything under a credential's name hidden, and credentials in text."""
    if value in (None, "") or isinstance(value, bool):
        return value
    if HIDDEN.search(name):
        return "[hidden]"
    if isinstance(value, dict):
        return {key: mask(item, key) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    return hide_credentials(value) if isinstance(value, str) else value


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def net_changes(rows):
    """Fold the journal into each row's net change, as ([{table, pk, before, after}], truncated, unclear).

    A row is followed by its whole contents, so it can change its key, and equal rows of a table without a key are
    counted one by one. A key deleted and inserted again is one change. What a truncation removed isn't known row by
    row. A table is unclear when its entries don't lead from one to the next, and then has no net changes."""
    entries, truncated, unclear = [], [], {}
    live, gone, held = {}, {}, {}  # by contents now, by key when deleted, by key now

    for row in rows:
        table, pk, before, after = row["table_name"], row["pk"], row["old_row"], row["new_row"]
        if row["op"] == "TRUNCATE":
            truncated += [table] if table not in truncated else []
            entries = [entry for entry in entries if entry["table"] != table]
            for index in (live, gone, held):
                for place in [place for place in index if place[0] == table]:
                    del index[place]
            continue

        def contents(values):
            return table, json.dumps(values, sort_keys=True)

        def key(values):
            return contents({name: values.get(name) for name in pk} if pk else values)

        entry = None
        if before is not None:
            same = live.get(contents(before))
            entry = same.pop() if same else None
            if entry is None and pk and (key(before) in held or key(before) in gone):
                unclear[table] = True
            elif pk:
                held.pop(key(before), None)
        # An inserted row may return to a deleted key through a later UPDATE.
        if after is not None and (entry is None and before is None or entry is not None and entry["before"] is None):
            matches = gone.get(key(after))
            if matches:
                if entry is not None:
                    entry["after"] = None
                entry = matches.pop()
                if not matches:
                    del gone[key(after)]
        if entry is None:
            entry = {"table": table, "pk": list(pk or ()), "before": before, "after": None}
            entries.append(entry)
        entry["after"] = after
        if after is not None:
            live.setdefault(contents(after), []).append(entry)
            if pk:
                held[key(after)] = entry
        elif entry["before"] is not None:
            gone.setdefault(key(entry["before"]), []).append(entry)
    return ([entry for entry in entries if entry["table"] not in unclear and (entry["before"], entry["after"]) != (None, None)],
            truncated, list(unclear))


def show(table, column, value):
    value = "[hidden]" if value is not None and (table, column) == ("app_private_setting", "value") else mask(value, column)
    text = value if value == "[hidden]" else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= VALUE_LIMIT else text[:VALUE_LIMIT] + "..."


def describe_changes(rows):
    entries, truncated, unclear = net_changes(rows)
    lines = [f"db: {len(entries)} row{'' if len(entries) == 1 else 's'} changed"]
    for table in truncated:
        lines.append(f"  truncated {table}: the rows it held are gone and aren't listed")
    for table in unclear:
        count = sum(row["table_name"] == table for row in rows)
        lines.append(f"  unclear {table}: {count} writes whose net change can't be told. They are in moopa_verify.change_log")
    for entry in entries[:ROW_LIMIT]:
        table, pk, before, after = entry.values()
        whole = after or before
        name = table + " " + (" ".join(show(table, column, whole[column]).strip('"') for column in pk)
                              or "(no primary key)")
        if before and after:
            values = {column: f"{show(table, column, before.get(column))} -> {show(table, column, after.get(column))}"
                      for column in after if before.get(column) != after.get(column)}
        elif after or not pk:
            values = {column: show(table, column, value) for column, value in whole.items()
                      if value is not None and column not in pk}
        else:
            values = {}
        lines.append(f"  {'~' if before and after else '+' if after else '-'} {name}" + (
            " {" + ", ".join(f"{column}: {value}" for column, value in values.items()) + "}" if values
            else " (written, no net change)" if before and after else ""))
    if len(entries) > ROW_LIMIT:
        lines.append(f"  and {len(entries) - ROW_LIMIT} more: verify sql \"SELECT * FROM moopa_verify.change_log\"")
    return "\n".join(lines)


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
    body.add_argument("--data", metavar="JSON", help="POST this JSON body, or - to read it from standard input")
    body.add_argument("--form", action="append", metavar="K=V", help="a form field; repeat for more")
    attempt.add_argument("--reset", action="store_true", help="restore the seed first")
    attempt.add_argument("--no-diff", action="store_true", help="don't print the rows changed")
    look = commands.add_parser("look", help="open a page in a browser and print what went wrong on it")
    target = look.add_mutually_exclusive_group(required=True)
    target.add_argument("path", nargs="?")
    target.add_argument("--current", action="store_true", help="inspect the open session without navigating")
    look.add_argument("--as", dest="actor", required=True, metavar="ACTOR", help="an actor in the cast, or anon")
    look.add_argument("--app", help="default: the actor's own")
    look.add_argument("--width", type=int, metavar="PX", help="320 to 3840, default 1280, fixed height 844")
    look.add_argument("--expect-refusal", metavar="ENDPOINT", help="expect a marked 409 on the current page")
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
    args = parser.parse_args(argv)
    if args.command == "look":
        if args.expect_refusal is not None and (not args.current or not args.expect_refusal.strip()):
            look.error("--expect-refusal needs --current and an endpoint name")
        if args.current and args.width is not None:
            look.error("--current preserves the open viewport. Omit --width.")
        if args.width is None:
            args.width = 1280
        if not 320 <= args.width <= 3840:
            look.error("--width must be between 320 and 3840")
    return args


def json_body(text):
    try:
        body = json.loads(sys.stdin.read() if text == "-" else text)
    except ValueError:
        raise Problem("--data isn't valid JSON.") from None
    if body is None:
        raise Problem("--data null would be sent as a GET. Leave --data out, or give '{}' for an empty POST.")
    return body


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
            return stack.look(args.path, actor=args.actor, app=args.app, width=args.width, close=args.close,
                              expect_refusal=args.expect_refusal)
        stack.require_running()
        if args.command == "sql":
            query = args.query if args.query is not None else sys.stdin.read()
            return subprocess.run(["docker", "exec", "-i", stack._container("db"), "psql", "-X", "-v",
                                   "ON_ERROR_STOP=1", "-U", "postgres", "-d", "verification"],
                                  input=query.encode()).returncode
        if args.command == "reseed":
            stack.configure()
            stack.reseed(stack.scan())
        elif not stack.sync(reset=args.command == "reset"):
            stack.refresh(INIT)
        print(f"{args.command} finished in {time.monotonic() - started:.1f}s")


def main():
    try:
        return run(parse(sys.argv[1:])) or 0
    except (RuntimeError, ValueError, OSError) as problem:
        print(f"verify: {hide_credentials(str(problem))}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
