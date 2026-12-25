#!/usr/bin/env node
// Bootstrap a local .env for a git worktree (or secondary checkout) with a unique
// COMPOSE_PROJECT_NAME and free MOOPA_HTTPS_PORT / MOOPA_HTTP_PORT.
// Never prints secret or token values from the source .env.

import fs from "node:fs";
import path from "node:path";
import net from "node:net";
import crypto from "node:crypto";
import { execFileSync } from "node:child_process";
import { runningStacks } from "./local-stacks.mjs";

const args = new Set(process.argv.slice(2));
if (args.has("--help") || args.has("-h")) {
  console.log(`Usage: node code/moopa/scripts/worktree-env.mjs [--force]

Creates a local .env in the current directory for running a worktree beside
another checkout:
  1. Copies the main checkout's dev .env if present (or preserves the current
     checkout's .env when --force is used in the main checkout), otherwise .env.example.
  2. Sets a unique COMPOSE_PROJECT_NAME and free MOOPA_HTTPS_PORT / MOOPA_HTTP_PORT,
     avoiding ports currently in use or reserved by other worktrees of this repo.

Options:
  --force     Overwrite an existing .env in the current directory
  -h, --help  Show this help`);
  process.exit(0);
}

const force = args.has("--force");
const cwd = path.resolve(process.cwd());
const targetEnv = path.join(cwd, ".env");

if (fs.existsSync(targetEnv) && !force) {
  console.log(".env already exists in this checkout (pass --force to regenerate).");
  process.exit(0);
}

function git(gitArgs) {
  try {
    return execFileSync("git", gitArgs, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch {
    return "";
  }
}

const gitDirRaw = git(["rev-parse", "--git-dir"]);
const gitCommonDirRaw = git(["rev-parse", "--git-common-dir"]);
const gitDir = gitDirRaw ? path.resolve(cwd, gitDirRaw) : "";
const gitCommonDir = gitCommonDirRaw ? path.resolve(cwd, gitCommonDirRaw) : "";
const isWorktree = Boolean(gitDir && gitCommonDir && gitDir !== gitCommonDir);
const mainRoot = gitCommonDir && path.basename(gitCommonDir) === ".git" ? path.dirname(gitCommonDir) : cwd;

const mainEnv = path.join(mainRoot, ".env");
const exampleEnv = path.join(cwd, ".env.example");

let sourcePath = "";
let sourceLabel = "";
if (isWorktree && fs.existsSync(mainEnv)) {
  sourcePath = mainEnv;
  sourceLabel = "main checkout .env";
} else if (fs.existsSync(targetEnv)) {
  sourcePath = targetEnv;
  sourceLabel = "existing .env";
} else if (fs.existsSync(exampleEnv)) {
  sourcePath = exampleEnv;
  sourceLabel = ".env.example";
} else {
  console.error("Could not find a main checkout .env, existing .env, or .env.example to copy from.");
  process.exit(1);
}

function readSlug() {
  const moopaJsonPath = path.join(cwd, "moopa.json");
  if (fs.existsSync(moopaJsonPath)) {
    try {
      const cfg = JSON.parse(fs.readFileSync(moopaJsonPath, "utf8"));
      if (typeof cfg.slug === "string" && cfg.slug.trim()) return cfg.slug.trim();
      if (typeof cfg.name === "string" && cfg.name.trim()) return cfg.name.trim();
    } catch {
      // fall back to directory name
    }
  }
  return path.basename(mainRoot);
}

function sanitize(value) {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^-+|-+$/g, "") || "moopa";
}

function collectReservedPorts() {
  const reserved = new Set();
  const porcelain = git(["worktree", "list", "--porcelain"]);
  if (!porcelain) return reserved;

  const worktreePaths = [];
  for (const line of porcelain.split(/\r?\n/)) {
    if (line.startsWith("worktree ")) {
      worktreePaths.push(path.resolve(line.slice("worktree ".length).trim()));
    }
  }

  for (const wtPath of worktreePaths) {
    if (wtPath === cwd) continue;
    const envPath = path.join(wtPath, ".env");
    if (!fs.existsSync(envPath)) continue;
    try {
      const text = fs.readFileSync(envPath, "utf8");
      for (const key of ["MOOPA_HTTPS_PORT", "MOOPA_HTTP_PORT"]) {
        const match = text.match(new RegExp(`^${key}=(\\d+)\\s*$`, "m"));
        if (match) reserved.add(Number(match[1]));
      }
    } catch {
      // ignore unreadable sibling .env
    }
  }
  return reserved;
}

function isPortFree(port, host) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.once("error", () => resolve(false));
    server.once("listening", () => {
      server.close(() => resolve(true));
    });
    server.listen({ port, host, exclusive: true });
  });
}

async function findFreePort(start, end, offset, skip = new Set()) {
  const span = end - start + 1;
  for (let i = 0; i < span; i++) {
    const port = start + ((offset + i) % span);
    if (skip.has(port)) continue;
    const freeAny = await isPortFree(port, "0.0.0.0");
    if (!freeAny) continue;
    const freeLocal = await isPortFree(port, "127.0.0.1");
    if (freeLocal) return port;
  }
  throw new Error(`No free TCP port found in range ${start}-${end}`);
}

function setEnvVar(content, key, value) {
  const activeRe = new RegExp(`^(${key}=.*)$`, "m");
  if (activeRe.test(content)) {
    return content.replace(activeRe, `${key}=${value}`);
  }
  const commentedRe = new RegExp(`^#\\s*(${key}=.*)$`, "m");
  if (commentedRe.test(content)) {
    return content.replace(commentedRe, `${key}=${value}`);
  }
  const suffix = content.endsWith("\n") ? "" : "\n";
  return `${content}${suffix}${key}=${value}\n`;
}

const slug = sanitize(readSlug());
const digest = crypto.createHash("sha256").update(cwd).digest();
const hash = digest.toString("hex").slice(0, 6);
const portOffset = digest.readUInt16BE(0);
const composeProjectName = `${slug}-wt-${hash}`;

const reservedPorts = collectReservedPorts();
const httpsPort = await findFreePort(8443, 8543, portOffset, reservedPorts);
reservedPorts.add(httpsPort);
const httpPort = await findFreePort(8080, 8180, portOffset, reservedPorts);

let envContent = fs.readFileSync(sourcePath, "utf8");
envContent = setEnvVar(envContent, "COMPOSE_PROJECT_NAME", composeProjectName);
envContent = setEnvVar(envContent, "MOOPA_HTTPS_PORT", String(httpsPort));
envContent = setEnvVar(envContent, "MOOPA_HTTP_PORT", String(httpPort));

fs.writeFileSync(targetEnv, envContent, { mode: 0o600 });

console.log(`Created .env from ${sourceLabel}`);
console.log(`  COMPOSE_PROJECT_NAME=${composeProjectName}`);
console.log(`  MOOPA_HTTPS_PORT=${httpsPort}`);
console.log(`  MOOPA_HTTP_PORT=${httpPort}`);
console.log(`Start with: make up  (apps at https://<app>.localhost:${httpsPort}/)`);
console.log("Stop when done: make down");

// Containers left behind by deleted worktrees use the memory this run needs. A report only: nothing is stopped here.
try {
  const gone = runningStacks().filter((s) => s.gone);
  if (gone.length) {
    console.log(`${gone.length} running Compose project(s) belong to folders that no longer exist: node code/moopa/scripts/local-stacks.mjs`);
  }
} catch {
  // Docker isn't running, so nothing is using its memory.
}
