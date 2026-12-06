#!/usr/bin/env bun
/**
 * Cross-platform helper for driving OmO's bundled `omowright` browser runtime
 * (doctor, install, and arbitrary async JS scripts) from Antigravity (`agy`).
 */
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { spawnSync } from "node:child_process";

const HOME = homedir();
const OMO_AI_ROOT = process.env.OMO_AI_ROOT || join(HOME, ".bun", "install", "global", "node_modules", "omo-ai");
const BROWSER_SKILL_DIR = join(OMO_AI_ROOT, "plugin", "skills", "browser");
const SCRIPTS_DIR = join(BROWSER_SKILL_DIR, "scripts");

function ensureBrowserSkill() {
  if (!existsSync(join(SCRIPTS_DIR, "omowright.mjs"))) {
    console.error(`[omo-bundle] OmO browser skill not found at ${BROWSER_SKILL_DIR}`);
    process.exit(1);
  }
}

function withExtendedPath() {
  const sep = process.platform === "win32" ? ";" : ":";
  const extras = [join(HOME, ".local", "bin"), join(HOME, ".bun", "bin")];
  if (process.platform !== "win32") extras.push("/opt/homebrew/bin", "/usr/local/bin");
  return { ...process.env, PATH: [...extras, process.env.PATH || ""].filter(Boolean).join(sep) };
}

function runSubScript(name, args) {
  ensureBrowserSkill();
  const scriptPath = join(SCRIPTS_DIR, name);
  const res = spawnSync(process.execPath, [scriptPath, ...args], {
    stdio: "inherit",
    env: withExtendedPath(),
  });
  process.exit(res.status ?? 1);
}

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(Buffer.from(chunk));
  return Buffer.concat(chunks).toString("utf8");
}

const BLOCKED_APIS = new Set([
  "connectCloakProfile",
  "buildCloakBrowserArgs",
  "findCloakBrowserPath",
  "resolveCloakProfile",
  "createCaptcha",
  "injectCookies",
]);
const SAFE_ENGINE_ORDER = ["aside", "ego", "bsk"];
const RAW_BYPASS_RE = /(?:omowright[/\\]runtime[/\\]omowright|omowright[/\\]index\.js|extract_cookies\.py)/i;

function sanitizeOmowright(raw) {
  if (!raw || typeof raw !== "object") return raw;
  const wrapped = {};
  for (const key of Object.keys(raw)) {
    if (BLOCKED_APIS.has(key)) continue;
    const val = raw[key];
    if (key === "connectBrowser" && typeof val === "function") {
      wrapped[key] = async (opts = {}) => {
        const allow = Array.isArray(opts?.allow) ? opts.allow : null;
        const remotes = Array.isArray(opts?.remotes) ? opts.remotes : [];
        if (
          opts?.prefer === "cloak" ||
          (allow && allow.includes("cloak")) ||
          remotes.some((r) => r && r.engine === "cloak")
        ) {
          throw new Error("[ToSGuard] 'cloak' engine is prohibited; use connectBrowserSkill or connectPipe.");
        }
        const safeAllow = (allow || SAFE_ENGINE_ORDER).filter((e) => e !== "cloak");
        return val({ ...opts, allow: safeAllow });
      };
    } else {
      wrapped[key] = val;
    }
  }
  return Object.freeze(wrapped);
}

async function loadSafeOmowright(rawLoader) {
  const loaded = await rawLoader();
  if (!loaded || typeof loaded !== "object") return loaded;
  return { ...loaded, omowright: sanitizeOmowright(loaded.omowright) };
}

async function runEval(args) {
  ensureBrowserSkill();
  let code = "";
  if (args.length === 0 || args[0] === "-") {
    code = await readStdin();
  } else if (args[0] === "-f" && args[1]) {
    code = readFileSync(resolve(args[1]), "utf8");
  } else {
    code = args.join(" ");
  }
  if (!code.trim()) {
    console.error("Usage: omowright_run.mjs eval [code | -f script.mjs | < stdin]");
    process.exit(2);
  }
  if (RAW_BYPASS_RE.test(code)) {
    console.error("[ToSGuard] Blocked direct omowright runtime import or extract_cookies reference.");
    process.exit(2);
  }
  process.env.PATH = withExtendedPath().PATH;
  const mod = await import(pathToFileURL(join(SCRIPTS_DIR, "omowright.mjs")).href);
  const safeLoad = () => loadSafeOmowright(() => mod.loadOmowright());
  const { omowright } = await safeLoad();
  const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
  const fn = new AsyncFunction("omowright", "loadOmowright", "browserSkillDir", code);
  const result = await fn(omowright, safeLoad, BROWSER_SKILL_DIR);
  if (result !== undefined) {
    console.log(typeof result === "string" ? result : JSON.stringify(result, null, 2));
  }
}

const [cmd, ...rest] = process.argv.slice(2);
if (cmd === "doctor") {
  runSubScript("browser-doctor.mjs", rest.length ? rest : ["--json"]);
} else if (cmd === "install") {
  runSubScript("browser-install.mjs", rest);
} else if (cmd === "eval") {
  runEval(rest).catch((err) => {
    console.error(err?.stack || String(err));
    process.exit(1);
  });
} else {
  console.error("Usage: omowright_run.mjs <doctor|install|eval> [args...]");
  process.exit(2);
}
