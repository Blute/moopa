"""Local, synthetic Hub verification. See docs/disposable.md."""
import argparse
import base64
from html import unescape
import json
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit

LABEL = "app.moopa.verification"
ROOT = Path.home() / ".local/share/moopa-verification"
ORIGIN = "http://localhost"


def command(*args, data=None, binary=False):
    # Neither command output nor stdin belongs in failure reports.
    result = subprocess.run(args, input=data.encode() if data is not None else None,
                            capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{args[0]} {args[1]} failed ({result.returncode})")
    return result.stdout if binary else result.stdout.decode().strip()


def docker(*args, **kwargs):
    return command("docker", *args, **kwargs)


def snapshot(repo, revision, destination, *paths):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "-C", repo, "archive", revision, *paths],
                       stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as files:
            for member in files:
                if Path(member.name).name == ".env":
                    raise ValueError("Refusing a tracked .env")
                files.extract(member, destination, filter="data")


def hub_env(database, password, key, origin, **extra):
    """The disposable Hub's environment: synthetic values only, never a project's .env."""
    return dict(
        APP_NAME="hub", APP_ENVIRONMENT="development", BASE_URL=origin,
        HUB_BASE_URL=origin, SYSADMIN_EMAIL="admin@example.com", DEPLOY_KEY=key,
        PROJECT_DSN_HOST=database, PROJECT_DSN_PORT="5432",
        PROJECT_DSN_DATABASE="verification", PROJECT_DSN_USERNAME="postgres",
        PROJECT_DSN_PASSWORD=password, RUSTCFML_WEBROOT="/var/www/code/www",
        RUSTCFML_MODE="production", RUSTCFML_PORT="80",
        CLOUDFLARE_ASSETS_BASE_URL="https://assets.invalid",
        CLOUDFLARE_ASSETS_SIGNING_KEY_B64=base64.b64encode(secrets.token_bytes(32)).decode(),
    ) | extra


class Run:
    def __init__(self, name):
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", name):
            raise ValueError("Use a short lowercase run name")
        self.path = ROOT / name
        self.name = "moopa-verify-" + name
        self.code = self.path / "code"

    def _record(self, key, value):
        (self.path / key).write_text(value)

    def _id(self, key):
        value = (self.path / key).read_text()
        if not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError("Invalid Docker ID")
        return value

    def _network(self):
        network = self._id("network")
        if docker("network", "inspect", "-f", '{{.Internal}} {{index .Labels "' + LABEL + '"}}',
                  network) != "true " + self.name:
            raise ValueError("Not this run's internal network")
        return network

    def _container(self, key):
        cid = self._id(key)
        identity = docker("inspect", "--type", "container", "-f",
                          '{{index .Config.Labels "' + LABEL + '"}} '
                          '{{range .NetworkSettings.Networks}}{{.NetworkID}}{{end}}', cid)
        if identity != self.name + " " + self._network():
            raise ValueError("Wrong container or network")
        return cid

    def _visitor(self):
        return Session(self)

    def _start(self, key, image, env, *options, args=(), networks=()):
        cid = docker("create", "--pull=never", "--name", self.name + "-" + key,
                     "--network", self._network(), "--label", LABEL + "=" + self.name,
                     "--env-file", "/dev/stdin", *options, image, *args,
                     data="".join(f"{k}={v}\n" for k, v in env.items()))
        self._record(key, cid)
        for network in networks:
            docker("network", "connect", network, cid)
        docker("start", cid)

    def _database_ready(self, cid):
        for _ in range(80):
            try:
                docker("exec", cid, "pg_isready", "-h", "127.0.0.1",
                       "-U", "postgres", "-d", "verification")
                return
            except RuntimeError:
                time.sleep(.25)
        raise RuntimeError("Database did not become ready")

    def sql(self, statements):
        return docker("exec", "-i", self._container("db"), "psql", "-XqAt",
                      "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", "verification",
                      data=statements)

    def up(self, repo, database_image, hub_image, subnet=None, *, first_run=False):
        for ref in (database_image, hub_image):
            if not ref or ref.startswith("-"):
                raise ValueError("Expected a local image reference")
        database_image, hub_image = (
            docker("image", "inspect", "-f", "{{.Id}}", ref)
            for ref in (database_image, hub_image)
        )
        revision = command("git", "-C", repo, "rev-parse", "HEAD")
        framework = command("git", "-C", repo, "rev-parse", revision + ":code/moopa")
        self.path.mkdir(mode=0o700, parents=True)
        self._record("revision", revision)
        snapshot(repo, revision, self.path, "code", "config/sql/moopa_init.sql")
        code = self.path / "code"
        snapshot(repo / "code/moopa", framework, code / "moopa")
        if first_run:
            if not (code / "shared/lib/setup_gate.cfc").is_file():
                raise ValueError("First run requires setup scaffolding. Use up after finalising setup.")
            manifest = json.loads(command("git", "-C", repo, "show", revision + ":moopa.json"))
        (code / "www/logs").mkdir(exist_ok=True)
        command("chmod", "-R", "a+rX", code)
        options = ["--subnet", subnet] if subnet else []
        self._record("network", docker("network", "create", "--internal", "--label",
                                      LABEL + "=" + self.name, *options, self.name))
        password = secrets.token_hex(32)
        self._start("db", database_image, dict(POSTGRES_DB="verification",
                    POSTGRES_PASSWORD=password), "--tmpfs", "/var/lib/postgresql:rw")
        self._database_ready(self._id("db"))
        if not first_run:
            for script in ("config/sql/moopa_init.sql", "code/moopa/config/init/cloudflare.sql"):
                self.sql((self.path / script).read_text())
        key = secrets.token_hex(32)
        self._start("hub", hub_image, hub_env(self.name + "-db", password, key, ORIGIN),
                    "-v", str(code) + ":/var/www/code:ro", "--tmpfs", "/var/www/code/www/logs:mode=1777")
        docker("exec", self._container("hub"), "curl", "--version")
        if first_run:
            self._first_run(key, manifest.get("icons"))
        else:
            self._initialise(key)
        print(revision, framework, "schema clean")

    def _first_run(self, key, icons):
        visitor = Session(self)
        for _ in range(40):
            try:
                status, _ = visitor.request("/")
                break
            except RuntimeError:
                time.sleep(.25)
        else:
            raise RuntimeError("Hub did not start")
        if status not in (302, 303) or visitor.redirect != "/setup/":
            raise RuntimeError("Expected empty Hub to redirect to setup")
        status, page = visitor.request("/setup/")
        if status != 200 or b'value="init-db"' not in page:
            raise RuntimeError("Missing setup form")
        status, _ = visitor.request("/setup/", form=dict(action="init-db"))
        if status not in (302, 303) or visitor.redirect != "/login/":
            raise RuntimeError("Setup did not complete")
        anonymous = Session(self)
        if anonymous.request("/")[0] not in (302, 303) or anonymous.redirect != "/login/":
            raise RuntimeError("Expected anonymous Hub to redirect to login")
        admin = Session(self).login("admin@example.com")
        if admin.request("/")[0] != 200:
            raise RuntimeError("Signed-in Hub failed")
        status, page = admin.request("/sysadmin/theme/")
        if status != 200:
            raise RuntimeError("System theme page failed")
        links = [unescape(href) for href in re.findall(
            r'<link rel="stylesheet" href="([^"]+)"', page.decode())]
        if icons:
            if icons not in links:
                raise RuntimeError("Missing configured icon stylesheet")
        else:
            self._check_bundled_icons(links)
        if self._preview(key) != "NOTHING TO DEPLOY":
            raise RuntimeError("Schema still differs after setup")
        print("First run passed: setup, sign-in, Hub, System and icon stylesheet links")

    def _check_bundled_icons(self, links):
        # Anonymous static URLs hide filenames and rewrite relative font URLs.
        # Compare the actual CSS with the pinned bundle, ignoring only font paths.
        def stylesheet(css):
            return re.sub(rb'url\([^)]*\.woff2"?\)', b'url(font)', css)

        vendor = self.path / "code/moopa/static/vendor"
        expected = {}
        for part in ("fontawesome", "solid", "regular", "brands"):
            files = list(vendor.glob(f"fontawesome-free-*/css/{part}.min.css"))
            if len(files) != 1:
                raise RuntimeError("Expected one pinned stylesheet for " + part)
            expected[stylesheet(files[0].read_bytes())] = files[0].name
        visitor = Session(self)
        for href in links:
            path = href.partition("?")[0]
            if not re.fullmatch(r"/(?:[A-Za-z0-9_-]+/)+[0-9a-f]{16}\.css", path) and not re.fullmatch(
                    r"/_moopa/static/vendor/fontawesome-free-[0-9.]+/css/[a-z]+\.min\.css", path):
                continue
            status, css = visitor.request(path)
            if status == 200:
                expected.pop(stylesheet(css), None)
            if not expected:
                return
        raise RuntimeError("Missing bundled icon stylesheets: " + ", ".join(sorted(expected.values())))

    def _initialise(self, key):
        statements = self._preview(key, initial=True)
        if "CREATE TABLE" not in statements or not statements.endswith(";"):
            raise RuntimeError("Expected initial schema SQL")
        self.sql("BEGIN;\n" + statements + "\nCOMMIT;")
        docker("restart", "-t", "1", self._container("hub"))
        if self._preview(key) != "NOTHING TO DEPLOY":
            raise RuntimeError("Schema still differs after initialisation")

    def _preview(self, key, *, initial=False):
        # An unfinalised starter redirects the root before Moopa sees the request.
        path = "/setup/" if (self.code / "shared/lib/setup_gate.cfc").exists() else "/"
        for _ in range(40):
            try:
                status, body = self._visitor().request(path + "?deploy=" + key)
            except RuntimeError:
                time.sleep(.25)
                continue
            if status == 200:
                return body.decode().strip()
            if initial and status == 500:
                # RustCFML appends its error page after Moopa's last SQL separator.
                sql, marker, _ = body.replace(b"\r\n", b"\n").partition(
                    b";\n\n<html><body><h1>500 Internal Server Error</h1>")
                # schemaSync can change existing columns or indexes before
                # creating missing tables. _initialise checks the whole preview.
                # Ignore only schemaSync's leading review comments when identifying
                # the first SQL statement. Keep them in the returned preview.
                first = re.sub(rb"\A(?:-- Review [A-Za-z0-9_.: -]+;\n\n)+", b"", sql.lstrip())
                if marker and first.startswith((b"ALTER TABLE ", b"DROP INDEX ", b"CREATE TABLE ")):
                    return sql.decode().strip() + ";"
            raise RuntimeError(f"Unexpected Hub schema response (HTTP {status})")
        raise RuntimeError("Hub schema preview unavailable")

    def down(self, remove=False):
        if not self.path.is_dir() or self.path.is_symlink():
            raise ValueError("Unknown run")
        if not re.fullmatch("[0-9a-f]{40,64}", (self.path / "revision").read_text()):
            raise ValueError("Invalid run directory")
        containers = {}
        if (self.path / "network").exists():
            network = self._network()
            for key in ("hub", "db"):
                if (self.path / key).exists():
                    containers[key] = self._container(key)
            members = docker("network", "inspect", "-f",
                             "{{range $id, $_ := .Containers}}{{$id}} {{end}}", network)
            if not set(members.split()).issubset(containers.values()):
                raise ValueError("Unexpected network membership")
            if remove:
                for key, cid in containers.items():
                    docker("rm", "-fv", cid)
                    (self.path / key).unlink()
                docker("network", "rm", network)
                (self.path / "network").unlink()
        if remove:
            shutil.rmtree(self.path)
        else:
            print("Dry run:", self.path, *containers)


class Session:
    def __init__(self, run):
        self.hub = run._container("hub")
        self.jar = "/tmp/verify-" + secrets.token_hex(16)
        self.started = False

    def request(self, path, *, form=None, obj=None):
        if not re.fullmatch(r"/[a-zA-Z0-9_./?&=%+-]*", path):
            raise ValueError("Expected an encoded app path")
        config = [f'url = "{ORIGIN}{path}"']
        if form is not None:
            config.append('data = "' + urlencode(form) + '"')
        if obj is not None:
            config.extend(['header = "Content-Type: application/json"',
                           'header = "X-Fetch-Request: true"',
                           'data = ' + json.dumps(json.dumps(obj))])
        raw = docker("exec", "-i", self.hub, "curl", "-q", "-sS", "--noproxy", "*",
                     "--max-time", "300", "--cookie", self.jar, "--cookie-jar", self.jar,
                     "-H", "Origin: " + ORIGIN, "-H", "Referer: " + ORIGIN + "/",
                     "-w", "%{http_code}\\n%{redirect_url}", "-K", "-", data="\n".join(config) + "\n", binary=True)
        response, _, redirect = raw.rpartition(b"\n")
        self.redirect = urlsplit(redirect.decode()).path
        body, status = response[:-3], response[-3:]
        return int(status), body

    def endpoint(self, path, endpoint="load", obj=None):
        status, body = self.request(path + "?" + urlencode({"X-Endpoint": endpoint}),
                                    obj={} if obj is None else obj)
        try:
            return status, json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return status, body

    def login(self, email):
        if not re.fullmatch(r"[a-zA-Z0-9._+-]+@example\.com", email):
            raise ValueError("Use a synthetic example.com account")
        if self.started:
            raise ValueError("Use a new Session for each sign-in")
        self.started = True
        self.request("/login/")
        status, _ = self.request("/login/", form=dict(action="start", email=email))
        if status not in (302, 303):
            raise RuntimeError("Sign-in did not start")
        _, page = self.request("/login/")
        match = re.search(r'href="([^"]+)"[^>]*>open the emailed link', page.decode())
        if not match:
            raise RuntimeError("Missing development link")
        token = parse_qs(urlsplit(unescape(match[1])).query)["t"][0]
        status, _ = self.request("/login/", form=dict(action="approve", t=token))
        if status not in (200, 302, 303):
            raise RuntimeError("Approval failed")
        status, _ = self.request("/login/", form=dict(action="continue"))
        if status not in (302, 303):
            raise RuntimeError("Continue failed")
        # Anonymous requests render the waiting form here. An authenticated
        # browser is redirected to the saved destination.
        if self.request("/login/")[0] not in (302, 303):
            raise RuntimeError("Hub did not establish a signed-in session")
        return self


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["up", "first-run", "down"])
    parser.add_argument("name")
    parser.add_argument("--database-image")
    parser.add_argument("--hub-image")
    parser.add_argument("--subnet")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    run = Run(args.name)
    if args.action in ("up", "first-run"):
        if not args.database_image or not args.hub_image:
            parser.error("Specify local images with --database-image and --hub-image")
        run.up(Path.cwd(), args.database_image, args.hub_image, args.subnet, first_run=args.action == "first-run")
    else:
        run.down(args.remove)
