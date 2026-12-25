#!/usr/bin/env node
// Lists this machine's running Docker Compose projects, and marks the ones whose folder is gone: usually a deleted
// worktree whose containers were never stopped. They keep using Docker's memory, and `make down` can't reach them.
// Reads container names, labels and start times only. A moved checkout looks the same as a deleted one, so nothing
// is stopped but a project named with --stop. Never removes a container, volume or image.

import fs from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const docker = (args) => execFileSync("docker", args, { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"], timeout: 30_000 });

// Gone only when the system says there is nothing at that path. A folder that can't be read may still be in use.
function isGone(dir) {
  try {
    fs.statSync(dir);
    return false;
  } catch (error) {
    return error.code === "ENOENT";
  }
}

// [{ name, dir, gone, days, ids }], the longest running first. Containers not started by Compose aren't listed.
export function runningStacks() {
  const ids = docker(["ps", "-q"]).split("\n").filter(Boolean);
  if (!ids.length) return [];
  const stacks = new Map();
  for (const line of docker(["inspect", "--format", "{{.Id}} {{.State.StartedAt}} {{json .Config.Labels}}", ...ids]).split("\n").filter(Boolean)) {
    const [id, started] = line.split(" ", 2);
    const labels = JSON.parse(line.slice(id.length + started.length + 2)) ?? {};
    const name = labels["com.docker.compose.project"];
    const dir = labels["com.docker.compose.project.working_dir"];
    // Without both labels there is no folder to check, so nothing here may call it gone.
    if (!name || !dir) continue;
    const key = `${name}\t${dir}`;
    const stack = stacks.get(key) ?? { name, dir, gone: isGone(dir), days: 0, ids: [] };
    stack.days = Math.max(stack.days, Math.floor((Date.now() - Date.parse(started)) / 86_400_000));
    stack.ids.push(id);
    stacks.set(key, stack);
  }
  return [...stacks.values()].sort((a, b) => b.days - a.days);
}

function main(args) {
  if (args.includes("--help") || args.includes("-h")) {
    console.log(`Usage: node code/moopa/scripts/local-stacks.mjs [--stop <project>]

Lists every running Compose project on this machine, with its age and folder.

  --stop <project>  Stop (not remove) that project's containers, if its folder no longer exists`);
    return 0;
  }
  const [option, target] = args;
  if (args.length && (option !== "--stop" || !target || args.length > 2)) {
    console.error("Usage: node code/moopa/scripts/local-stacks.mjs [--stop <project>]");
    return 64;
  }

  let stacks;
  try {
    stacks = runningStacks();
  } catch {
    console.error("Docker didn't answer. Is it running?");
    return 1;
  }

  if (target) {
    const left = stacks.filter((s) => s.gone && s.name === target);
    if (!left.length) {
      console.error(`No running project called ${target} has lost its folder, so nothing was stopped.`);
      return 1;
    }
    docker(["stop", ...left.flatMap((s) => s.ids)]);
    console.log(`Stopped ${target}. Its containers and volumes are kept.`);
    return 0;
  }

  if (!stacks.length) {
    console.log("No Compose projects are running.");
    return 0;
  }
  for (const s of stacks) {
    console.log(`${s.gone ? "FOLDER GONE" : "running    "}  ${s.name}  ${s.ids.length} container(s), up ${s.days} day(s)  ${s.dir}`);
  }
  const gone = stacks.filter((s) => s.gone).length;
  if (gone) {
    console.log(`\n${gone} project(s) have no folder at that path any more: deleted, or moved and maybe still in use. Stop one with --stop <project>.`);
  }
  return 0;
}

if (process.argv[1] && fs.realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) process.exitCode = main(process.argv.slice(2));
