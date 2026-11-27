// Sidebar block: branches, PRs/MRs and pipelines of every open space, grouped by space.
// Data comes from the ci-watch core: the mod hands it
// the live spaces and their terminals (`sync`), the core discovers, polls GitHub/GitLab within a
// rate budget and drops entries of closed spaces. Hooks in Claude Code / Codex add PRs and pushes.
import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { checking, exec, hc, home, layout, notify, props, readTextFile, spaces, terminals, theme, window, writeTextFile } from "herdr";

const PYTHONS = ["python3", "/usr/local/bin/python3", "/opt/homebrew/bin/python3"];
// Relative to the real location of the installed mod symlink.
const REPO_BIN_RELATIVE = "../../bin/ci-watch";
const FAST_MS = 20000;   // while anything runs
const SLOW_MS = 120000;  // otherwise (the core decides what is actually due)
// Red: failed pipeline or merge conflict. Yellow: pipelines running. Green: open PR/MR, ready (not merged yet).
// Grey: merged, closed, or a branch without a PR — nothing to do.
const tone = (it) => (it.result === "failure" ? "red" : it.result === "running" ? "yellow"
  : it.pr?.state === "open" ? "green" : "grey");
// Theme ANSI colors (Herdr's own "done" is blue — agent status, not CI).
// Own saturated colors (GitHub's): Herdr's theme has no green, and its "blocked" reads as orange.
const paint = (t, name) => ({ red: "#f0443a", yellow: "#e3b341", green: "#2ea043", grey: t.muted })[name] ?? t.muted;
const MARK = { running: "●", success: "✓", failure: "✗", none: "·", pending: "●", cancelled: "–" };
let python = null;

let paths = null;
async function resolvePaths() {
  if (paths) return paths;
  for (const p of PYTHONS) {
    try {
      const script = `import json, os, pathlib, sys
h = pathlib.Path.home()
base = pathlib.Path(os.path.expanduser(os.environ.get("CI_WATCH_HOME") or os.environ.get("AM_HOME") or "~/.config/ci-watch"))
(base / "state").mkdir(parents=True, exist_ok=True)
installed = h / ".local/bin/ci-watch"
repo = (h / ".config/herdr-app/mods/ci-watch").resolve() / sys.argv[1]
print(json.dumps({"bin": str(installed if installed.is_file() else repo.resolve()), "spaces": str(base / "state/ci-watch-spaces.json")}))`;
      const result = await exec(p, ["-I", "-c", script, REPO_BIN_RELATIVE], { timeout: 4000 });
      if (result.code === 0) { python = p; paths = JSON.parse(result.stdout); return paths; }
    } catch {}
  }
  throw new Error("Python 3 not found or CI Watch paths unavailable");
}

function find(node, id) {
  if (!node) return null;
  if (node.id === id) return node;
  for (const child of node.children ?? []) { const f = find(child, id); if (f) return f; }
  return null;
}
const narrow = () => (find(layout(), "sidebar")?.size?.px ?? Infinity) < 160;

async function core(args) {
  const selected = await resolvePaths();
  const r = await exec(python, ["-I", selected.bin, ...args], { timeout: 60000 });
  let data = null;
  try { data = JSON.parse(r.stdout || "null"); } catch {}
  if (!data || data.error) throw new Error(data?.error || r.stderr.trim().split("\n").pop() || "ci-watch failed");
  return data;
}

// Live local spaces with their terminals. Sub-agents (no herdr labels) follow their parent's space.
function snapshot() {
  const list = spaces().filter((s) => !s.machine);
  const terms = terminals().filter((t) => t.state !== "finished" && t.state !== "exited");
  const byAddr = new Map(terms.map((t) => [t.address, t]));
  const spaceOf = (t, depth = 0) => {
    const own = t?.labels?.["herdr.space"];
    if (own) return own;
    if (!t?.parent || depth > 8) return null;
    return spaceOf(byAddr.get(t.parent), depth + 1);
  };
  const out = list.map((s) => ({ id: s.id, name: s.name, terminals: [] }));
  const index = new Map(out.map((s) => [s.id, s]));
  for (const t of terms) {
    const sp = index.get(spaceOf(t));
    if (sp && t.cwd) sp.terminals.push({ address: t.address, cwd: t.cwd, branch: t.branch ?? null });
  }
  return { spaces: out };
}

const ago = (ts) => {
  if (!ts) return "";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return `${Math.round(s)}s`;
  if (s < 5400) return `${Math.round(s / 60)}m`;
  return `${Math.round(s / 3600)}h`;
};
const clock = (ts) => { const d = new Date(ts * 1000); return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
// When it last changed (state, checks, commit), else when it appeared: "14:32" today, else "27 Nov".
const stamp = (it) => {
  const ts = it.changed ?? it.created;
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toDateString() === new Date().toDateString() ? clock(ts) : `${d.getDate()} ${MONTHS[d.getMonth()]}`;
};
// What needs attention first: failures, running, open PRs, then finished/merged, then plain branches.
const rank = (it) => (it.result === "failure" ? 0 : it.result === "running" ? 1
  : it.pr && it.pr.state === "open" ? 2 : it.pr ? 3 : 4);
const byImportance = (a, b) => rank(a) - rank(b) || (b.changed ?? b.created ?? 0) - (a.changed ?? a.created ?? 0);
const repoName = (r) => (r ?? "").split("/").pop();

// The chain people read: "checks ✓ → merged → main ●".
function stages(it) {
  const parts = [];
  if (it.pr?.conflict && it.pr.state === "open") parts.push("conflict");
  if (it.checks && it.checks.state !== "none") parts.push(`checks ${MARK[it.checks.state] ?? it.checks.state}`);
  if (it.pr?.state === "merged") parts.push("merged");
  if (it.pr?.state === "closed") parts.push("closed");
  if (it.post_merge) parts.push(`after merge ${MARK[it.post_merge.state] ?? it.post_merge.state}`);
  return parts.join(" → ");
}

function failText(it) {
  const what = it.pr ? `${it.pr.url}` : `${it.repo} ${it.branch} (${(it.sha ?? "").slice(0, 8)})`;
  const conflict = it.pr?.state === "open" && it.pr.conflict && it.checks?.state !== "failure";
  const where = it.post_merge?.state === "failure" ? "The pipeline after merge failed"
    : conflict ? "The PR/MR has a merge conflict with its target branch" : "CI failed";
  const jobs = it.checks?.failing?.length ? ` Failing: ${it.checks.failing.join(", ")}.` : "";
  const link = it.post_merge?.state === "failure" ? it.post_merge.url : it.checks?.url;
  return `[ci-watch] ${where}: ${what}.${jobs}${link ? " " + link : ""} Please look into it.`;
}

// Demo data for screenshots: layout props {"demo": true}. No sync, no network, made-up repositories.
const DEMO_SPACES = { "demo-api": "api", "demo-web": "web-app" };
function demoData() {
  const now = Date.now() / 1000;
  const pr = (number, repo, branch, state, extra = {}) => ({ number, url: `https://github.com/acme/${repo}/pull/${number}`,
    title: extra.title ?? branch, state, conflict: Boolean(extra.conflict) });
  const ok = { state: "success", url: null, failing: [] };
  const item = (o) => ({ source: "hook", host: "github", sha: "4f2c9a1e", post_merge: null, checks: ok, terminal: "demo-agent",
    created: now - 3600, ...o, id: `demo-${o.repo}-${o.branch}`, repo: `acme/${o.repo}` });
  return { items: [
    item({ space: "demo-api", repo: "billing-api", branch: "fix/invoice-rounding", pr: pr(48, "billing-api", "fix/invoice-rounding", "open"),
      checks: { state: "failure", url: null, failing: ["test (3.12)", "lint"] }, phase: "checks", result: "failure", changed: now - 240 }),
    item({ space: "demo-api", repo: "billing-api", branch: "feat/webhooks", pr: pr(51, "billing-api", "feat/webhooks", "open"),
      checks: { state: "running", url: null, failing: [] }, phase: "checks", result: "running", changed: now - 60 }),
    item({ space: "demo-api", repo: "billing-api", branch: "chore/deps", pr: pr(46, "billing-api", "chore/deps", "merged"),
      post_merge: { state: "success", url: null, failing: [] }, phase: "done", result: "success", changed: now - 5400 }),
    item({ space: "demo-web", repo: "dashboard", branch: "feat/dark-mode", pr: pr(212, "dashboard", "feat/dark-mode", "open", { conflict: true }),
      phase: "checks", result: "failure", changed: now - 900 }),
    item({ space: "demo-web", repo: "dashboard", branch: "fix/chart-tooltip", pr: pr(215, "dashboard", "fix/chart-tooltip", "open"),
      phase: "checks", result: "success", changed: now - 1500 }),
    item({ space: "demo-web", repo: "dashboard", branch: "release/2.4", pr: pr(209, "dashboard", "release/2.4", "merged"),
      post_merge: { state: "running", url: null, failing: [] }, phase: "post_merge", result: "running", changed: now - 120 }),
    item({ space: "demo-web", repo: "design-tokens", branch: "feat/spacing-scale", pr: null, checks: { state: "none", url: null, failing: [] },
      phase: "pushed", result: "none", source: "cwd", changed: null, created: now - 86400 * 2 }),
  ], rate: {}, paused_until: null, errors: [], synced_at: now };
}

export default class CiWatch extends View {
  init(_props, cx) {
    this.data = null;
    this.error = null;
    this.loading = false;
    this.last = 0;
    this.seen = null; // id -> result, to notify only on transitions
    this.hover = null;
    this.spacesText = undefined;
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem("folded") || "null"); } catch {}
    this.folded = new Set(saved ?? []);
    this.demo = Boolean(props()?.demo ?? _props?.demo);
    if (this.demo) { this.data = demoData(); this.folded = new Set(); return; }
    if (checking()) return;
    this.sync(cx);
    cx.timer.every(5000, (cx) => {
      if (!window()?.visible) return;
      const running = (this.data?.items ?? []).some((i) => i.result === "running");
      if (Date.now() - this.last >= (running ? FAST_MS : SLOW_MS)) this.sync(cx);
    });
  }

  sync(cx) {
    if (this.demo || this.loading) return;
    this.loading = true;
    this.last = Date.now();
    cx.spawn(async (cx) => {
      try {
        const selected = await resolvePaths();
        const spacesFile = () => selected.spaces;
        const text = JSON.stringify(snapshot());
        if (this.spacesText === undefined) this.spacesText = await readTextFile(spacesFile());
        if (text !== this.spacesText) {
          try { await writeTextFile(spacesFile(), text, this.spacesText ?? null); }
          catch { await writeTextFile(spacesFile(), text, await readTextFile(spacesFile())); }
          this.spacesText = text;
        }
        const data = await core(["sync", "--spaces", spacesFile()]);
        this.notifyChanges(data.items ?? []);
        this.data = data;
        this.error = null;
      } catch (e) { this.error = String(e.message ?? e); }
      this.loading = false;
      cx.notify();
    });
  }

  notifyChanges(items) {
    const first = this.seen === null;
    const prev = this.seen ?? new Map();
    this.seen = new Map(items.map((i) => [i.id, i.result]));
    if (first) return;
    for (const it of items) {
      const was = prev.get(it.id);
      if (it.result === "failure" && was !== "failure") {
        notify({ title: `${it.pr?.conflict && it.checks?.state !== "failure" ? "Merge conflict" : "CI failed"} · ${repoName(it.repo)}`, body: `${it.branch}${it.pr ? " · #" + it.pr.number : ""}`, level: "error", timeout: 15000 });
      } else if (it.result === "success" && was === "running" && it.pr?.state === "merged") {
        notify({ title: `Merged and green · ${repoName(it.repo)}`, body: it.branch, level: "success", timeout: 6000 });
      }
    }
  }

  act(cx, args) {
    if (this.demo) return;
    cx.spawn(async (cx) => {
      try { await core(args); } catch (e) { this.error = String(e.message ?? e); }
      this.last = 0;
      cx.notify();
    });
  }

  tell(cx, it) {
    if (this.demo) { notify({ title: "Sent to the agent", body: "demo", level: "info", timeout: 3000 }); return; }
    cx.spawn(async (cx) => {
      const r = await hc(["send", it.terminal, failText(it)]).catch((e) => ({ code: 1, stderr: String(e) }));
      notify(r.code === 0
        ? { title: "Sent to the agent", body: it.terminal, level: "info", timeout: 3000 }
        : { title: "Couldn't reach the agent", body: (r.stderr || "").trim().slice(0, 200), level: "warning", timeout: 6000 });
      cx.notify();
    });
  }

  fold(id) {
    this.folded.has(id) ? this.folded.delete(id) : this.folded.add(id);
    try { localStorage.setItem("folded", JSON.stringify([...this.folded])); } catch {}
  }

  render(cx) {
    const t = theme();
    if (narrow()) return div().size_full().bg(t.chrome).border_t(1).border_color(t.border);
    const d = this.data;
    const items = d?.items ?? [];
    const live = this.demo ? new Map(Object.entries(DEMO_SPACES)) : new Map(spaces().map((s) => [s.id, s.name]));
    const termAlive = this.demo ? new Set(["demo-agent"]) : new Set(terminals().filter((x) => x.state === "live").map((x) => x.address));

    const groups = new Map();
    for (const it of items) {
      const key = it.space ?? "other";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(it);
    }
    for (const list of groups.values()) list.sort(byImportance);
    const best = (key) => Math.min(...groups.get(key).map(rank));
    const order = [...groups.keys()].sort((a, b) => (a === "other") - (b === "other") || best(a) - best(b));

    const header = (key, list) => {
      const open = !this.folded.has(key);
      const bad = list.some((i) => i.result === "failure");
      const busy = list.some((i) => i.result === "running");
      return h_flex().id(`cw-g-${key}`).px(8).pt(8).h(28).flex_none().gap(6).items_center().text_size(10.5)
        .text_color(t.muted).cursor_pointer().hover((s) => s.text_color(t.dim))
        .on_click((_e, cx) => { this.fold(key); cx.notify(); })
        .child(div().min_w(0).truncate().child(key === "other" ? "Other" : live.get(key) ?? key))
        .child(div().child(String(list.length)))
        .when(!open && bad, (el) => el.child(div().size(6).rounded(3).bg(paint(t, "red"))))
        .when(!open && !bad && busy, (el) => el.child(div().size(6).rounded(3).bg(paint(t, "yellow"))))
        .child(div().flex_1())
        .when(!open, (el) => el.child(svg("mods/workspace-chrome/chevron-right.svg").size(11).flex_none().text_color(t.dim)));
    };

    const row = (it) => {
      const color = paint(t, tone(it));
      const url = it.result === "failure" && it.post_merge?.state === "failure" ? it.post_merge.url
        : it.pr?.url ?? it.checks?.url ?? it.post_merge?.url ?? null;
      const title = [it.pr ? "#" + it.pr.number : null, repoName(it.repo), it.branch].filter(Boolean).join(" · ");
      const chain = stages(it);
      const hot = this.hover === it.id;
      const attention = it.result === "failure" || it.result === "running";
      const tip = [
        it.pr?.title, [it.repo, it.branch].filter(Boolean).join(" · "), it.sha ? `commit ${it.sha.slice(0, 8)}` : null, chain || null,
        it.checks?.failing?.length ? `Failing: ${it.checks.failing.join(", ")}` : null,
        it.terminal ? `From terminal ${it.terminal}${termAlive.has(it.terminal) ? "" : " (closed)"}` : null,
        `Updated ${ago(it.updated)} ago · via ${it.source}`, url ? "Click to open" : null,
      ].filter(Boolean).join("\n");
      const canTell = it.result === "failure" && it.terminal && termAlive.has(it.terminal);
      return h_flex().id(`cw-${it.id}`).px(8).h(28).flex_none().rounded(8).items_center().gap(8).cursor_pointer()
        .hover((s) => s.bg(t.hover)).tooltip(tip)
        .on_hover((on, cx) => { if (on) this.hover = it.id; else if (this.hover === it.id) this.hover = null; cx.notify(); })
        .on_click(() => { if (url) exec("open", [url]).catch(() => {}); })
        .child(div().flex_none().size(6).rounded(3).bg(color))
        .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(attention || hot ? t.foreground : t.dim).child(title))
        .when(!hot, (el) => el.child(div().flex_none().text_size(10.5).text_color(t.muted).child(stamp(it))))
        .when(canTell, (el) => el.child(div().id(`cw-tell-${it.id}`).flex_none().px(6).h(20).rounded(6).items_center()
          .text_size(10.5).text_color(paint(t, "red")).border_1().border_color(paint(t, "red")).hover((s) => s.bg(t.hover))
          .tooltip("Paste the failure into the agent's terminal")
          .on_click((_e, cx) => { cx.stop_propagation(); this.tell(cx, it); }).child("Tell agent")))
        .when(hot, (el) => el.child(div().id(`cw-x-${it.id}`).flex_none().text_color(t.dim).hover((s) => s.text_color(t.foreground))
          .tooltip("Remove").on_click((_e, cx) => { cx.stop_propagation(); this.act(cx, ["remove", it.id]); })
          .child(svg("mods/workspace-chrome/x.svg").size(11))));
    };

    const rows = order.flatMap((key) => {
      const list = groups.get(key);
      return [header(key, list), ...(this.folded.has(key) ? [] : list.map(row))];
    });
    const paused = d?.paused_until ? `Paused until ${clock(d.paused_until)} (rate limit)` : null;
    const errs = [this.error, ...(d?.errors ?? []).slice(0, 2).map((e) => (typeof e === "string" ? e : e.message ?? JSON.stringify(e)))].filter(Boolean);

    return v_flex().size_full().min_h(0).bg(t.chrome).border_t(1).border_color(t.border).text_size(13)
      .child(h_flex().px(16).h(41).pt(14).pb(5).flex_none().items_center().gap(6)
        .child(div().flex_none().text_size(11.5).font_medium().text_color(t.dim).child("CI"))
        .child(div().flex_1().min_w(0).truncate().text_size(11).text_color(t.dim)
          .child(items.length ? `· ${items.filter((i) => i.result === "running").length} running` : ""))
        .when(this.loading, (el) => el.child(svg("mods/workspace-chrome/spinner.svg").size(11).flex_none().text_color(t.dim).spin(900)))
        .child(div().id("cw-refresh").flex_none().text_color(t.dim).hover((s) => s.text_color(t.foreground)).tooltip("Refresh now")
          .on_click((_e, cx) => this.sync(cx)).child(svg("mods/workspace-chrome/clock.svg").size(13))))
      .when(Boolean(paused), (el) => el.child(div().px(16).text_size(11.5).text_color(t.working).child(paused)))
      .when(errs.length > 0, (el) => el.child(div().px(16).text_size(11).text_color(t.blocked).truncate().tooltip(errs.join("\n")).child(errs[0])))
      .when(Boolean(d) && items.length === 0, (el) => el.child(div().px(16).text_size(12).text_color(t.dim).child("No pushes or PRs in open spaces.")))
      .child(v_flex().id("cw-list").flex_1().min_h(0).px(8).overflow_y_scrollbar().mode("always").children(rows));
  }
}
