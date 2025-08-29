// zoom-controller/server.js
import express from "express";
import cors from "cors";
import fs from "fs";
import path from "path";
import dotenv from "dotenv";
import { fileURLToPath } from "url";
import { spawn, spawnSync } from "child_process";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

/** ==== .env を複数候補から読み込み ==== */
(function loadDotenv() {
  const candidates = [
    path.join(__dirname, ".env"),        // zoom-controller/.env
    path.join(__dirname, "..", ".env"),  // 親(app)/.env
    path.join(process.cwd(), ".env"),    // 実行CWD/.env
    process.env.ENV_PATH                 // 任意に明示
  ].filter(Boolean);

  const found = candidates.find(p => {
    try { return fs.existsSync(p) && fs.statSync(p).isFile(); } catch { return false; }
  });

  if (found) {
    dotenv.config({ path: found });
    console.log(`[env] loaded: ${found}`);
  } else {
    console.warn("[env] .env not found. Using process.env only.");
  }
})();

/** ==== Express / CORS ==== */
const app = express();
app.use(express.json());
app.use(cors({
  origin: (origin, cb) => {
    if (!origin || ["http://localhost:3000"].includes(origin)) return cb(null, true);
    return cb(new Error("Not allowed by CORS"));
  },
  credentials: true
}));
app.options("*", cors());

const PORT = 3001;
const isWindows = process.platform === "win32";
const isMac = process.platform === "darwin";

/** ==== ユーティリティ ==== */
function getJoinParams(req) {
  const meetingId = (
    req.body?.meetingId ||
    process.env.MEETING_ID ||
    process.env.ZOOM_MEETING_ID ||
    ""
  ).toString();

  const pwd = (
    req.body?.password ||
    process.env.MEETING_PWD ||
    process.env.ZOOM_PASSWORD ||
    ""
  ).toString();

  const name = (
    req.body?.name ||
    process.env.ZOOM_NAME ||
    ""
  ).toString();

  if (!meetingId) {
    const hint = `MEETING_ID/ZOOM_MEETING_ID が未指定です。受信 body=${JSON.stringify(req.body || {})}`;
    const err = new Error(hint);
    err.code = "NO_MEETING_ID";
    throw err;
  }
  return { meetingId, pwd, name };
}

function buildZoomUrl(meetingId, pwd, name) {
  let url = `zoommtg://zoom.us/join?action=join&confno=${encodeURIComponent(meetingId)}`;
  if (pwd)  url += `&pwd=${encodeURIComponent(pwd)}`;
  if (name) url += `&uname=${encodeURIComponent(name)}`;
  return url;
}

// 子プロセスを Promise 化
function runChild(cmd, args) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, { windowsHide: true, stdio: "ignore", detached: false });
    child.on("error", reject);
    child.on("exit", code => code === 0 ? resolve() : reject(new Error(`${cmd} exited ${code}`)));
  });
}

// Windows で URL を既定ハンドラ（Zoom）に安全に渡す
async function openUrlWindows(url) {
  const errors = [];

  // ① rundll32（安定）
  try {
    await runChild("rundll32", ["url.dll,FileProtocolHandler", url]);
    return { ok: true, method: "rundll32" };
  } catch (e) { errors.push(`rundll32: ${e.message}`); }

  // ② explorer.exe
  try {
    await runChild("explorer.exe", [url]);
    return { ok: true, method: "explorer.exe" };
  } catch (e) { errors.push(`explorer: ${e.message}`); }

  // ③ cmd /c start（URL を二重引用符で囲む）
  try {
    const quoted = `"${url.replace(/"/g, '""')}"`;
    await runChild("cmd", ["/c", "start", "", quoted]);
    return { ok: true, method: "cmd-start" };
  } catch (e) { errors.push(`cmd-start: ${e.message}`); }

  const err = new Error(`Failed to open URL on Windows. ${errors.join(" | ")}`);
  err.code = "WIN_OPEN_URL_FAILED";
  throw err;
}

// AHK 実行（leave 用）
function pickAhkExe() {
  const candidates = [
    process.env.AHK_PATH,                                           // .env 優先
    "C:\\Program Files\\AutoHotkey\\v2\\AutoHotkey64.exe",
    "C:\\Program Files\\AutoHotkey\\v2\\AutoHotkey.exe",
    "C:\\Program Files\\AutoHotkey\\v2\\AutoHotkey64_UIA.exe",
    "C:\\Program Files\\AutoHotkey\\v2\\AutoHotkey32.exe",
    "C:\\Program Files\\AutoHotkey\\v2\\AutoHotkey32_UIA.exe",
    "C:\\Program Files\\AutoHotkey\\UX\\AutoHotkeyUX.exe",
    "AutoHotkey64.exe",
    "AutoHotkey.exe"
  ].filter(Boolean);

  for (const p of candidates) {
    try { fs.accessSync(p); return p; } catch {}
  }
  // PATH 検索
  for (const n of ["AutoHotkey64.exe", "AutoHotkey.exe"]) {
    const out = spawnSync("where", [n], { encoding: "utf8" });
    if (out.status === 0) {
      const line = out.stdout.split(/\r?\n/).find(s => s.trim().toLowerCase().endsWith(".exe"));
      if (line) return line.trim();
    }
  }
  throw new Error("AutoHotkey 実行ファイルが見つかりません。AHK v2 をインストールするか、AHK_PATH を .env に設定してください。");
}

function runAhk(scriptPath, args = []) {
  return new Promise((resolve, reject) => {
    const ahkExe = pickAhkExe();
    const child = spawn(ahkExe, [scriptPath, ...args], { windowsHide: true, stdio: "ignore" });
    child.on("error", reject);
    child.on("exit", code => (code === 0 ? resolve() : reject(new Error(`AHK exited ${code}`))));
  });
}

/** ==== スクリプトパス ==== */
const scriptsDir = path.join(__dirname, "scripts");
const leaveAhk = path.join(scriptsDir, "leave_zoom.ahk");

/** ==== ルート ==== */
app.get("/health", (_req, res) => res.json({ ok: true }));
app.get("/debug/env", (_req, res) => {
  res.json({
    ok: true,
    platform: process.platform,
    env: {
      MEETING_ID: process.env.MEETING_ID,
      ZOOM_MEETING_ID: process.env.ZOOM_MEETING_ID,
      MEETING_PWD: !!process.env.MEETING_PWD,
      ZOOM_PASSWORD: !!process.env.ZOOM_PASSWORD,
      ZOOM_NAME: process.env.ZOOM_NAME || ""
    }
  });
});

// 参加: OS の URL ハンドラで起動（Windowsは & 安全対応）
app.post("/zoom/join", async (req, res) => {
  let meetingId, pwd, name, url;
  try {
    ({ meetingId, pwd, name } = getJoinParams(req));
    url = buildZoomUrl(meetingId, pwd, name);
  } catch (e) {
    console.error("[JOIN_PARAM_ERROR]", e);
    return res.status(400).json({ ok: false, error: e.message || String(e) });
  }

  try {
    if (isWindows) {
      const result = await openUrlWindows(url);
      return res.json({ ok: true, method: result.method });
    } else if (isMac) {
      await runChild("open", [url]);
      return res.json({ ok: true, method: "open" });
    } else {
      // Linux/その他
      await runChild("xdg-open", [url]);
      return res.json({ ok: true, method: "xdg-open" });
    }
  } catch (e) {
    console.error("[JOIN_ERROR]", e);
    return res.status(500).json({ ok: false, error: e.message || String(e) });
  }
});

// 退出: AHK v2 で Alt+Q → Enter（leave_zoom.ahk は v2 構文）
app.post("/zoom/leave", async (_req, res) => {
  try {
    await runAhk(leaveAhk);
    res.json({ ok: true });
  } catch (e) {
    console.error("[LEAVE_ERROR]", e);
    res.status(500).json({ ok: false, error: e.message || String(e) });
  }
});

app.listen(PORT, () => {
  console.log(`Zoom controller listening on http://localhost:${PORT}`);
});
