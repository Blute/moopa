"""The runner behind scripts/test. See docs/testing.md.

Each run has its own PostgreSQL in memory, on a Docker network with no way out. The schema is made once and each
server test file gets a copy of that database and an engine process of its own. The engines share one container:
starting a container for each file takes longer than most files do."""
import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import re
import secrets
import signal
import subprocess
import sys
import threading
import time

from disposable import docker, hub_env
from verify_stack import (Problem, available_subnets, check_link, check_machine, find_worktree, is_environment_file,
                          quiet, read_settings)

LABEL = "app.moopa.tests"
CACHE = Path.home() / ".cache/moopa-tests"
HERE = Path(__file__).resolve().parent
KINDS = {".server.cfm": "server", ".script.mjs": "script"}
# A file of one of these types in a feature's folder is either a test or a mistake: it would never run.
CODE = (".cfm", ".mjs", ".cjs", ".js")
MARK = "MOOPA_TEST "
PROCESS = "MOOPA_PROCESS "
SAVED = CACHE / "schemas"  # A stopped PostgreSQL server each, about 50 MB. The database container sees only this folder.
SAVED_SCHEMAS = 5
SPARE_COPIES = 4
KEPT_COPIES = 20
MEMORY_EACH = 400 * 1024 ** 2  # An engine, its connections and its copy of the database, with room to spare.
SLOW = 6
NEW_SEED = -1


# ---------------------------------------------------------------------------- which tests


def find_tests(worktree, other_folders=()):
    """Every test as {feature: [path from tests/]}. Refuses one that would never run because of its name or place."""
    root, features = worktree / "tests", {}
    if not root.is_dir():
        return features
    for path in [*root.iterdir(), *(root / "shared").rglob("*")]:
        if path.is_file() and path.name.endswith(tuple(KINDS)):
            raise Problem(f"{path.relative_to(worktree)} would never run. Put it in its feature's folder: tests/<feature>.")
    for folder in sorted(path for path in root.iterdir() if path.is_dir() and path.name not in ("shared", *other_folders)):
        files = sorted(path for path in folder.rglob("*") if path.is_file()
                       and "node_modules" not in path.relative_to(folder).parts)
        tests = [path for path in files if path.name.endswith(tuple(KINDS))]
        strays = [path for path in files if path.suffix in CODE and path not in tests]
        if strays:
            raise Problem(f"{strays[0].relative_to(worktree)} would never run. End a test's name in "
                          f"{' or '.join(KINDS)}, and keep shared code in tests/shared. A folder that "
                          "isn't for this command is named under other_folders in tests/features.json.")
        if tests:
            features[folder.name] = [str(path.relative_to(root)) for path in tests]
    return features


def pattern(text):
    """A path pattern: * and ? stay inside one folder, ** crosses folders."""
    parts = re.findall(r"\*\*/?|.", text)
    return re.compile("".join({"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(p) or re.escape(p)
                              for p in parts), re.S)


def read_map(worktree):
    """tests/features.json as { feature: patterns }, the patterns that affect nothing, and the folders that aren't features."""
    path = worktree / "tests/features.json"
    if not path.exists():
        return {}, [], []
    try:
        given = json.loads(path.read_text())
    except ValueError as error:
        raise Problem(f"tests/features.json isn't valid JSON: {error}") from None

    def texts(value, where):
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise Problem(f"tests/features.json: {where} must be a list of texts.")
        return value

    if not isinstance(given, dict) or set(given) - {"features", "affects_nothing", "other_folders"} or not isinstance(
            given.get("features", {}), dict):
        raise Problem('tests/features.json must be { "features": { "<feature>": [patterns] }, "affects_nothing": [patterns], '
                      '"other_folders": [names] }.')
    return ({name: [pattern(item) for item in texts(value, name)] for name, value in given.get("features", {}).items()},
            [pattern(item) for item in texts(given.get("affects_nothing", []), "affects_nothing")],
            texts(given.get("other_folders", []), "other_folders"))


def changed_files(worktree, base):
    """Every path that differs from where this branch left the base, uncommitted and new files included.
    None when Git can't say."""
    def git(*args):
        result = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True)
        return result.stdout if result.returncode == 0 else None

    for name in [base] if base else ["origin/HEAD", "origin/main"]:
        if start := git("merge-base", "HEAD", name):
            break
    else:
        if base:
            raise Problem(f"Git can't compare this branch with {base}.")
        return None
    # Without renames, a moved file counts under its old path as well as its new one.
    lists = (git("diff", "--name-only", "--no-renames", "-z", start.strip()),
             git("ls-files", "--others", "--exclude-standard", "-z"))
    return None if None in lists else sorted({path for text in lists for path in text.split("\0") if path})


def affected(paths, features, links, nothing):
    """The features the changed paths affect, and the reason for running all of them when one can't be placed."""
    if paths is None:
        return set(features), "Git can't say what changed"
    found = set()
    for path in paths:
        parts = path.split("/")
        if parts[0] == "tests" and len(parts) > 2 and parts[1] in features:
            found.add(parts[1])
            continue
        owners = {name for name, patterns in links.items() if any(p.fullmatch(path) for p in patterns)}
        if owners:
            found |= owners
        elif not any(p.fullmatch(path) for p in nothing):
            return set(features), f"tests/features.json doesn't say what {path} affects"
    return found, None


# ---------------------------------------------------------------------------- the machine


def remove_run(run):
    """Removes a run's containers and network. Whether none is left."""
    def left():
        return (docker("ps", "-aq", "--filter", f"label={LABEL}={run}").split(),
                docker("network", "ls", "-q", "--filter", f"label={LABEL}={run}").split())

    try:
        containers, networks = left()
        if containers:
            subprocess.run(["docker", "rm", "-fv", *containers], capture_output=True)
        for network in networks:
            subprocess.run(["docker", "network", "rm", network], capture_output=True)
        return not (containers or networks) or left() == ([], [])
    except RuntimeError:
        return False


def clear_dead_runs():
    """A run holds a lock on its own file for as long as it lives. One that can be locked belongs to a run that died.
    The file stays until everything of the run's is gone, so a later run can try again."""
    for path in (CACHE / "runs").glob("moopa-test-*"):
        try:
            file = open(path)
        except FileNotFoundError:
            continue  # Its own run, or another one, has just cleared it.
        with file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            if remove_run(path.name):
                path.unlink(missing_ok=True)


@contextmanager
def new_run():
    (CACHE / "runs").mkdir(mode=0o700, parents=True, exist_ok=True)
    SAVED.mkdir(mode=0o700, exist_ok=True)
    name = "moopa-test-" + secrets.token_hex(6)
    path = CACHE / "runs" / name
    # Locked under another name first, so nobody ever finds it unlocked.
    draft = path.with_name("new-" + name)
    with open(draft, "w") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        draft.rename(path)
        try:
            yield name
        finally:
            for sign in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(sign, signal.SIG_IGN)
            if remove_run(name):
                path.unlink(missing_ok=True)
            else:
                print("Docker didn't remove everything this run made. The next run will try again.", file=sys.stderr)


def default_jobs():
    """Three quarters of the processors, as the database needs some, and no more than the free memory holds."""
    jobs = max(1, (os.cpu_count() or 2) * 3 // 4)
    try:
        free = int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())[1]) * 1024
        jobs = min(jobs, max(1, free // MEMORY_EACH))
    except (OSError, TypeError):
        pass  # Not Linux. Docker's own machine sets the limit there.
    return jobs


def check_mounts(worktree):
    """Refuse a tree whose mounts would show the engine an environment file or anything outside the project."""
    for top in (worktree / "code", worktree / "tests"):
        if top.is_symlink():
            raise Problem(f"{top.relative_to(worktree)} is a link. Tests need the project's own folder.")
        for folder, folders, names in os.walk(top):
            for name in names + folders:
                path = Path(folder) / name
                if is_environment_file(name):
                    raise Problem(f"Refusing to mount {path.relative_to(worktree)}: move environment files out of ./{top.name}.")
                if path.is_symlink():
                    check_link(path, top, f"The engine sees only ./{top.name}.")


def engine_image(worktree):
    """The image the project's Dockerfile builds on. The code is mounted, so nothing is built."""
    path = worktree / "Dockerfile"
    text = path.read_text() if path.is_file() else ""
    defaults = dict(re.findall(r"^\s*ARG\s+(\w+)=(\S+)", text, re.M | re.I))
    stages = re.findall(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", text, re.M | re.I)
    if not stages:
        raise Problem("The project's Dockerfile doesn't name an engine image.")
    names = {name.lower(): image for image, name in stages if name}
    image = stages[-1][0]
    while image.lower() in names:
        image = names.pop(image.lower())
    return re.sub(r"\$\{?(\w+)\}?", lambda match: defaults.get(match[1], ""), image)


# ---------------------------------------------------------------------------- the database and the engine


class Server:
    def __init__(self, run, worktree, settings):
        self.run, self.worktree = run, worktree
        self.database_image, self.image = settings["database_image"], engine_image(worktree)
        self.password = secrets.token_hex(24)
        self.label = ("--label", f"{LABEL}={run}", "--label", f"{LABEL}.worktree={worktree}")
        self.count, self.counting = 0, threading.Lock()
        self.wanted, self.spares, self.used = 0, deque(), deque()
        self.maker, self.cleaner = ThreadPoolExecutor(1), ThreadPoolExecutor(1)

    def fetch(self):
        self.ids = []
        for image, pinned in ((self.database_image, self.database_image == "postgres:18"), (self.image, True)):
            found = quiet(docker, "image", "inspect", "-f", "{{.Id}}", image)
            if found is None and pinned:
                print("Fetching " + image, flush=True)
                quiet(docker, "pull", "-q", image)
                found = quiet(docker, "image", "inspect", "-f", "{{.Id}}", image)
            if found is None:
                raise Problem(f"There is no image {image} on this machine. Build or pull it as the project or its "
                              "operator describes.")
            self.ids.append(found)

    def start(self):
        self.fetch()
        label = self.label

        def network(*options):
            docker("network", "create", "--internal", *label, *options, self.run)
            return True

        if quiet(network) is None:
            # Usually Docker's own address pool is used up, so take a small range nothing else has.
            subnets = available_subnets()
            if not any(quiet(network, "--subnet", next(subnets, "")) for _ in range(5)):
                raise Problem("Docker couldn't create a network for the tests.")
        with ThreadPoolExecutor(2) as pool:
            for step in [pool.submit(self.start_engines), pool.submit(self.start_database)]:
                step.result()

    def start_engines(self):
        # The engines run in here, one process for each file.
        user = ["--user", f"{os.getuid()}:{os.getgid()}"] if sys.platform == "linux" else []
        docker("run", "-d", "--init", "--pull=never", "--name", self.run + "-engine", "--network", self.run, *self.label, *user,
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "-v", f"{self.worktree / 'code'}:/var/www/code:ro", "-v", f"{self.worktree / 'tests'}:/var/www/tests:ro",
               "-w", "/var/www/code/moopa/scripts/server_tests", "--entrypoint", "sleep", self.image, "infinity")

    def start_database(self, fresh=False):
        """A server with the schema in template_schema, from the copy saved by an earlier run when there is one."""
        copy = SAVED / (self.schema_key() + ".tar")
        self.saved = not fresh and copy.exists()
        settings = ["postgres", "-c", "max_connections=500", "-c", "fsync=off", "-c", "full_page_writes=off",
                    "-c", "synchronous_commit=off", "-c", "jit=off", "-c", "autovacuum=off", "-c", "moopa.disposable=on"]
        # A saved server is unpacked where the image would make a new one, and its start is then the ordinary one.
        unpack = ('set -e; mkdir -p "$PGDATA"; chmod 700 "$PGDATA"; tar -xf "$0" -C "$PGDATA"; '
                  'chown -R postgres:postgres "$PGDATA"; exec docker-entrypoint.sh "$@"')
        start = (["--entrypoint", "sh", self.database_image, "-c", unpack, "/saved/" + copy.name] if self.saved
                 else [self.database_image])
        docker("run", "-d", "--pull=never", "--name", self.run + "-db", "--network", self.run, *self.label,
               "--tmpfs", "/var/lib/postgresql:rw", "--shm-size", "256m", "-v", f"{SAVED}:/saved:ro",
               "--env-file", "/dev/stdin", *start, *settings,
               data=f"POSTGRES_PASSWORD={self.password}\nPOSTGRES_INITDB_ARGS=-c fsync=off\n")
        # The image starts a temporary server first, which doesn't listen on an address.
        until = time.monotonic() + (15 if self.saved else 60)
        while quiet(docker, "exec", self.run + "-db", "pg_isready", "-q", "-h", "127.0.0.1", "-U", "postgres") is None:
            running = quiet(docker, "inspect", "-f", "{{.State.Running}}", self.run + "-db") == "true"
            if time.monotonic() > until or not running:
                if not self.saved:
                    raise Problem("The test database didn't start.")
                return self.start_again()  # The saved copy is damaged.
            time.sleep(.02)
        if self.saved:
            copy.touch()
            self.psql(f"ALTER ROLE postgres PASSWORD '{self.password}';")

    def start_again(self):
        """A new server with a schema of its own, in place of the saved one."""
        (SAVED / (self.schema_key() + ".tar")).unlink(missing_ok=True)
        docker("rm", "-f", self.run + "-db")
        self.start_database(fresh=True)

    def psql(self, statements, database="postgres"):
        result = subprocess.run(["docker", "exec", "-i", self.run + "-db", "psql", "-XqAt", "-v", "ON_ERROR_STOP=1",
                                 "-U", "postgres", "-d", database], input=statements, capture_output=True, text=True)
        if result.returncode:
            raise Problem("The test database refused: " + result.stderr.strip()[:600])
        return result.stdout.strip()

    def schema_key(self):
        """What the schema is made from. A definition can also call other code, so check_schema has the last word."""
        digest = hashlib.sha256("\0".join(self.ids).encode())
        code = self.worktree / "code"
        files = [path for path in code.rglob("*.cfc") if any(
            part.startswith("tables") for part in path.relative_to(code).parts[:-1])]
        files += [*(code / "moopa/lib").glob("*.cfc"), *(code / "moopa/scripts/server_tests").glob("*.cf*"),
                  HERE / "run_tests.py", *self.setup_sql()]
        for path in sorted(files):
            digest.update(str(path.relative_to(self.worktree) if path.is_relative_to(self.worktree) else path.name).encode())
            digest.update(b"\0" + hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()[:32]

    def setup_sql(self):
        return [path for name in ("config/sql/moopa_init.sql", "code/moopa/config/init/cloudflare.sql")
                if (path := self.worktree / name).is_file()]

    def make_schema(self):
        """The database every test starts from. The whole server is saved with it, for the next run."""
        self.psql("CREATE DATABASE template_schema TEMPLATE template0;")
        for path in self.setup_sql():
            self.psql(path.read_text(), "template_schema")
        result = self.engine("template_schema", {"MOOPA_TEST_SCHEMA": "apply"}, 120)
        if "done" not in result:
            raise Problem("The schema couldn't be made from the table definitions.\n" + result["crash"])
        self.close_template()
        draft = SAVED / f"{self.run}.new"
        try:
            with open(draft, "wb") as file:
                subprocess.run(["docker", "exec", self.run + "-db", "pg_basebackup", "-U", "postgres", "-D", "-", "-Ft",
                                "-X", "fetch", "-c", "fast"], stdout=file, stderr=subprocess.DEVNULL, check=True)
            draft.chmod(0o644)
            draft.replace(SAVED / (self.schema_key() + ".tar"))
        finally:
            draft.unlink(missing_ok=True)
        for old in sorted(SAVED.glob("*.tar"), key=lambda path: path.stat().st_mtime)[:-SAVED_SCHEMAS]:
            old.unlink(missing_ok=True)

    def close_template(self):
        """A database can be copied only while nothing is connected to it."""
        self.psql("""ALTER DATABASE template_schema ALLOW_CONNECTIONS false;
            SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity WHERE datname = 'template_schema';""")

    def schema_is_current(self):
        with self.copy() as database:
            result = self.engine(database, {"MOOPA_TEST_SCHEMA": "check"}, 120)
        if "done" not in result:
            raise Problem("The schema couldn't be checked against the table definitions.\n" + result["crash"])
        return result["done"]["changes"] == 0

    def stop_cleaning(self):
        for pool in (self.maker, self.cleaner):
            pool.shutdown(wait=False, cancel_futures=True)

    def expect(self, wanted):
        """Makes the next copies while files run, so a file seldom waits for its own. PostgreSQL makes one at a time."""
        with self.counting:
            self.wanted = wanted
            spares, self.spares = self.spares, deque()
        for spare in spares:
            spare.exception()  # The template can't change while it is being copied.
        with self.counting:
            self.make_spares()

    def make_spares(self):
        while self.wanted and len(self.spares) < SPARE_COPIES:
            self.wanted -= 1
            self.spares.append(self.make_copy())

    def make_copy(self):
        self.count += 1
        database = f"test_{self.count}"

        def make():
            self.psql(f"CREATE DATABASE {database} TEMPLATE template_schema STRATEGY FILE_COPY;")
            return database

        return self.maker.submit(make)

    @contextmanager
    def copy(self):
        with self.counting:
            made = self.spares.popleft() if self.spares else self.make_copy()
            self.make_spares()
        database = made.result()
        try:
            yield database
        finally:
            # Only to give the memory back during a long run. The whole server goes at the end.
            self.used.append(database)
            if len(self.used) > KEPT_COPIES:
                self.cleaner.submit(self.psql, f"DROP DATABASE IF EXISTS {self.used.popleft()} WITH (FORCE);")

    def engine(self, database, extra, timeout):
        """Runs one engine process to its last word: { done } or { crash }, with every failure on the way."""
        env = hub_env(self.run + "-db", self.password, secrets.token_hex(16), "https://hub.example.com",
                      PROJECT_DSN_DATABASE=database, **extra)
        process = subprocess.Popen(
            ["docker", "exec", "--env-file", "/dev/stdin", self.run + "-engine",
             "sh", "-c", f'echo "{PROCESS}$$"; exec rustcfml run.cfm'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        inside = []  # The engine's process number in the container.
        late = threading.Event()

        def end():
            # Ending docker exec leaves what it started running, so that is ended first.
            for number in inside:
                subprocess.run(["docker", "exec", self.run + "-engine", "sh", "-c", f"kill -9 {number}"], capture_output=True)
            process.kill()

        def stop():
            late.set()
            end()

        timer = threading.Timer(timeout, stop)
        timer.start()
        result, said = {"failures": []}, []
        try:
            process.stdin.write("".join(f"{key}={value}\n" for key, value in env.items()))
            process.stdin.close()
            for line in process.stdout:
                if not inside and line.startswith(PROCESS):
                    inside.append(int(line.removeprefix(PROCESS)))
                    continue
                before, marked, event = line.strip().partition(MARK)
                if not marked:
                    if before:
                        said.append(before)
                    continue
                event = json.loads(event)
                if event["event"] == "fail":
                    result["failures"].append(event)
                elif event["event"] == "crash":
                    result["crash"] = "\n".join([event["message"].strip(), *event["at"][:6]])
                else:
                    # Nothing after this counts, and an engine can take seconds to close down.
                    result["done"] = event
                    break
        finally:
            timer.cancel()
            end()
            process.stdout.close()
            process.wait()
        result["said"] = said
        if "done" not in result and "crash" not in result:
            result["crash"] = (f"Still running after {timeout} seconds, so it was stopped." if late.is_set() else
                               "The engine stopped before the file reached its end.") + "".join(
                                   "\n" + line for line in said[-8:])
        return result


# ---------------------------------------------------------------------------- running a file


def run_server(server, test, timeout):
    with server.copy() as database:
        result = server.engine(database, {"MOOPA_TEST_FILE": test}, timeout)
    checks = result["done"]["checks"] if "done" in result else None
    problems = [failure["label"] + where(server.worktree / "tests" / test, failure["label"])
                + f"\n    expected: {show(failure['expected'])}\n    found:    {show(failure['found'])}"
                for failure in result["failures"]]
    if checks is None:
        problems.append(result["crash"].replace("/var/www/tests/", "tests/").replace("/var/www/code/", "code/")
                        .replace("\n", "\n    "))
    elif checks == 0:
        problems.append("It has no checks.")
    return checks or 0, problems, result["said"]


def where(path, label):
    """The line that holds a check's label. The engine's own line numbers are off after a call to another file."""
    lines = path.read_text(errors="replace").splitlines()
    written = label.replace("#", "##")
    found = [number for number, line in enumerate(lines, 1)
             if '"' + written.replace('"', '""') + '"' in line or "'" + written.replace("'", "''") + "'" in line]
    return f"  (line {found[0]})" if len(found) == 1 else ""


class Scripts:
    """The Node processes under way, each with whatever it started in a process group of its own."""

    def __init__(self):
        self.running, self.stopped, self.lock = set(), False, threading.Lock()

    def start(self, *command, **options):
        with self.lock:
            if self.stopped:
                raise KeyboardInterrupt
            process = subprocess.Popen(command, start_new_session=True, **options)
            self.running.add(process)
            return process

    def end(self, process):
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)

    def finished(self, process):
        self.end(process)  # What the test left running.
        with self.lock:
            self.running.discard(process)

    def stop(self):
        with self.lock:
            self.stopped = True
            for process in self.running:
                self.end(process)


def run_script(worktree, test, timeout, scripts):
    # Only what Node needs to start: a test never sees the project's or the person's settings.
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "TMPDIR") if key in os.environ}
    try:
        process = scripts.start("node", "--test-reporter=tap", str(worktree / "tests" / test), cwd=worktree, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                errors="replace")
    except FileNotFoundError:
        raise Problem("Script tests need Node on PATH.") from None
    try:
        output, errors = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        return 0, [f"Still running after {timeout} seconds, so it was stopped."], []
    finally:
        scripts.finished(process)
        process.wait()
    counts = dict(re.findall(r"^# (tests|pass|skipped|todo) (\d+)$", output, re.M))
    tests = int(counts.get("tests", 0))
    problems = []
    if process.returncode:
        problems.append((output + errors).strip()[-6000:].replace("\n", "\n    ") or f"Node exited {process.returncode}.")
    elif not tests:
        problems.append("It has no tests.")
    elif skipped := int(counts.get("skipped", 0)) + int(counts.get("todo", 0)):
        problems.append(f"{skipped} of its tests did not run (skipped or todo).")
    return tests, problems, []


def show(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return (text if len(text) <= 1500 else text[:1500] + f" … ({len(text)} characters)") or '""'


def run_all(worktree, tests, args):
    began = time.monotonic()
    history = CACHE / "times.json"
    try:
        times = json.loads(history.read_text())
    except (OSError, ValueError):
        times = {}
    key = lambda test: f"{worktree}/tests/{test}"  # noqa: E731
    seed = secrets.randbelow(10 ** 6) if args.random in (None, NEW_SEED) else args.random
    random.Random(seed).shuffle(tests)
    if args.random is None:
        # The slowest first, so none is left running alone at the end. A new file may be slow.
        tests.sort(key=lambda test: -times.get(key(test), 1e6))
    else:
        print(f"Random order {seed}")
    results, taken, stopping, scripts = {}, {}, threading.Event(), Scripts()
    servers = [test for test in tests if test.endswith(".server.cfm")]
    ready = server = None

    def one(test):
        if stopping.is_set():
            return
        start = time.monotonic()
        if test in servers:
            found = run_server(server, test, args.timeout)
        else:
            found = run_script(worktree, test, args.timeout, scripts)
        taken[test] = time.monotonic() - start
        results[test] = found
        checks, problems, _ = found
        print(f"{'FAIL' if problems else 'ok  '}  {test}  {checks} check{'' if checks == 1 else 's'}  {taken[test]:.1f} s", flush=True)

    def everything(pool, names):
        try:
            for future in [pool.submit(one, test) for test in names]:
                future.result()
        except BaseException:
            # The pool waits for its threads, so end what they are waiting for.
            stopping.set()
            scripts.stop()
            if server:
                remove_run(server.run)
            raise

    if servers:
        check_machine()
        check_mounts(worktree)
        settings = read_settings(worktree)
        clear_dead_runs()
        with new_run() as name:
            server = Server(name, worktree, settings)
            server.start()
            saved = server.saved
            if not saved:
                server.make_schema()
            ready = time.monotonic() - began
            server.expect(len(servers) + saved)
            try:
                with ThreadPoolExecutor(args.jobs) as pool:
                    current = pool.submit(server.schema_is_current) if saved else None
                    everything(pool, tests)
                    if current and not current.result():
                        # A table definition took something from a file the key doesn't cover. Nothing just run counts.
                        print("The saved schema is out of date. Making it again and starting over.", flush=True)
                        results.clear()
                        server.expect(0)
                        server.start_again()
                        server.make_schema()
                        server.expect(len(servers))
                        everything(pool, tests)
            finally:
                server.stop_cleaning()
    else:
        if any((CACHE / "runs").glob("moopa-test-*")):
            with suppress(Problem):  # Without Docker there is nothing to clear, and scripts don't need it.
                check_machine()
                clear_dead_runs()
        with ThreadPoolExecutor(args.jobs) as pool:
            everything(pool, tests)

    failed = {test: result for test, result in results.items() if result[1]}
    for test, (_, problems, said) in sorted(failed.items()):
        print(f"\nFAIL  tests/{test}")
        for problem in problems:
            print("  - " + problem)
        if said:
            print("  It also printed:" + "".join("\n    " + line[:300] for line in said[-10:]))
    slowest = sorted(taken, key=lambda test: -taken[test])[:5]
    if len(tests) > 1:
        print("\nSlowest: " + ", ".join(f"{test} {taken[test]:.1f} s" for test in slowest))
    for test in slowest:
        if taken[test] > SLOW:
            print(f"Split tests/{test} or shorten its waits: a run can't finish before its slowest file.")
    checks = sum(result[0] for result in results.values())
    print(f"\n{'FAILED' if failed else 'PASSED'}: {len(results)} file{'' if len(results) == 1 else 's'}, {checks} checks, "
          + (f"{len(failed)} failed, " if failed else "") + f"{time.monotonic() - began:.1f} s"
          + (f" ({ready:.1f} s to get the database ready, {'saved' if saved else 'new'} schema)" if ready else ""))
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = CACHE / f"times.{os.getpid()}"
    draft.write_text(json.dumps(times | {key(test): round(taken[test], 2) for test in taken}))
    draft.replace(history)
    return 1 if failed or len(results) != len(tests) else 0


def parse(argv):
    parser = argparse.ArgumentParser(prog="test", description="Run the project's permanent tests. See code/moopa/docs/testing.md.")
    parser.add_argument("feature", nargs="*", help="a folder in tests, or one file in it")
    parser.add_argument("--all", action="store_true", help="run every test")
    parser.add_argument("--changed", action="store_true", help="run what this branch's changes affect")
    parser.add_argument("--base", metavar="REF", help="with --changed, compare with this instead of origin's default branch")
    parser.add_argument("--list", action="store_true", help="print the tests that would run, and stop")
    parser.add_argument("--jobs", type=int, default=default_jobs(), help="files at once (default: %(default)s here)")
    parser.add_argument("--random", type=int, nargs="?", const=NEW_SEED, metavar="SEED", help="run the files in a random order")
    parser.add_argument("--timeout", type=int, default=60, help="seconds a file may take (default: %(default)s)")
    args = parser.parse_args(argv)
    if bool(args.feature) + args.all + args.changed != 1:
        parser.error("name a feature, or give --changed or --all")
    if args.base and not args.changed:
        parser.error("--base goes with --changed")
    if args.jobs < 1 or args.timeout < 1:
        parser.error("--jobs and --timeout start at 1")
    return args


def choose(worktree, args):
    links, nothing, other_folders = read_map(worktree)
    features = find_tests(worktree, other_folders)
    if unknown := sorted(set(links) - set(features)):
        raise Problem(f"tests/features.json names {unknown[0]}, which has no tests in tests/{unknown[0]}.")
    if args.all:
        chosen = set(features)
        if other_folders:
            print("Not run by this command: " + ", ".join(f"tests/{name}" for name in other_folders))
    elif args.changed:
        chosen, why = affected(changed_files(worktree, args.base), features, links, nothing)
        if why:
            print(f"Running everything: {why}.")
        elif not chosen:
            print("Nothing that changed affects a test.")
            return None
        else:
            print("Affected: " + ", ".join(sorted(chosen)))
    else:
        tests = []
        for name in args.feature:
            name = name.removeprefix("tests/").rstrip("/")
            found = features.get(name) or [test for tests_ in features.values() for test in tests_ if test == name]
            if not found:
                raise Problem(f"No tests found for {name}. Features with tests: {', '.join(features) or 'none'}.")
            tests += found
        return list(dict.fromkeys(tests))
    tests = [test for name in sorted(chosen) for test in features[name]]
    if not tests:
        raise Problem("No tests found. docs/testing.md in code/moopa says how to add one.")
    return tests


def main(argv=None):
    args = parse(argv)

    def interrupted(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGHUP, interrupted)
    try:
        worktree = find_worktree()
        tests = choose(worktree, args)
        if tests is None:
            return 0
        if args.list:
            print("\n".join(tests))
            return 0
        return run_all(worktree, tests, args)
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"test: {error}", file=sys.stderr)
        return 1
