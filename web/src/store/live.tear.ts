/** Model test of the control room's optimistic live state (liveSlice + liveThunks).
 *
 *  The real store and thunks run; only the HTTP client is replaced by a fake back-office whose
 *  requests the test executes and answers in any order (network reordering). The one rule checked:
 *  at rest, one periodic poll is enough for the screen to show what the server really holds. */
import { assert, choice, host, test, type Choice } from "@anomaly/tear/mbt";
import { api } from "../api";
import { makeStore } from "./index";
import { selectView } from "./liveSlice";
import { fetchRegie, sendCommand, toggleMute } from "./liveThunks";

type Kind = "poll" | "scene" | "mute";
type Req = { n: number; kind: Kind; arg: string; executed: boolean; answer?: unknown; resolve: (v: unknown) => void; reject: (e: unknown) => void };
type Truth = { scene: string; muted: boolean; rev: number };

class App {
  store = makeStore();
  truth: Truth = { scene: "idle", muted: false, rev: 1 };
  reqs: Req[] = [];
  n = 0;
  synced = false;
  constructor() {
    const enqueue = (kind: Kind, arg: string) => new Promise((resolve, reject) => {
      this.reqs.push({ n: ++this.n, kind, arg, executed: false, resolve, reject });
    });
    const a = api as unknown as Record<string, unknown>;
    a.regie = () => enqueue("poll", "");
    a.liveCommande = (cmd: string, corps: Record<string, string>) => enqueue(cmd as Kind, corps.valeur ?? "");
    a.regieMute = (m: boolean) => enqueue("mute", String(m));
  }
  live() {
    const t = this.truth;
    return { scene: t.scene, mic_muted: t.muted, rev: t.rev };
  }
  /** The back-office handles the request now (its answer is computed, the client has not got it yet). */
  exec(r: Req) {
    const t = this.truth;
    if (r.kind === "scene") { t.scene = r.arg; t.rev += 1; r.answer = { ok: true, live: this.live(), rev: t.rev }; }
    else if (r.kind === "mute") { t.muted = r.arg === "true"; t.rev += 1; r.answer = { ok: true, muted: t.muted, rev: t.rev }; }
    else r.answer = { live: this.live(), audio: { mic_on: false, muted: t.muted, level_db: null }, rev: t.rev };
    r.executed = true;
  }
}

const flush = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

type Act =
  | { op: "poll" } | { op: "sync" } | { op: "scene"; v: string } | { op: "mute"; v: boolean }
  | { op: "exec"; n: number } | { op: "deliver"; n: number } | { op: "fail"; n: number };

const regie = host<App, Act, unknown, unknown>({
  open: () => new App(),
  act: async (app, a) => {
    const d = app.store.dispatch;
    app.synced = false;
    if (a.op === "poll") void d(fetchRegie());
    else if (a.op === "sync") {
      // The Régie's periodic poll (every 3 s) at rest: sent, handled and answered in one go.
      void d(fetchRegie());
      await flush();
      const r = app.reqs.find((x) => x.kind === "poll" && !x.executed)!;
      app.exec(r);
      app.reqs = app.reqs.filter((x) => x !== r);
      r.resolve(r.answer);
      app.synced = true;
    }
    else if (a.op === "scene") void d(sendCommand("scene", { valeur: a.v }));
    else if (a.op === "mute") void d(toggleMute(a.v));
    else {
      const r = app.reqs.find((x) => x.n === a.n)!;
      if (a.op === "exec") app.exec(r);
      else {
        app.reqs = app.reqs.filter((x) => x !== r);
        if (a.op === "deliver") r.resolve(r.answer);
        else r.reject(new Error("503"));
      }
    }
    await flush();
    return null;
  },
  observe: (app) => {
    const v = selectView(app.store.getState());
    return {
      inflight: app.reqs.map((r) => ({ n: r.n, kind: r.kind, arg: r.arg, executed: r.executed })),
      pending: Object.keys(app.store.getState().live.pending),
      shown: v ? { scene: v.live.scene ?? null, muted: v.live.mic_muted ?? null } : null,
      truth: app.truth,
      synced: app.synced,
    };
  },
});

type Snap = { inflight: { n: number; kind: Kind; executed: boolean }[]; pending: string[]; shown: { scene: string | null; muted: boolean | null } | null; truth: Truth; synced: boolean };

export default test<Act, null, { regie: typeof regie }>({
  id: "live-optimistic",
  maxSteps: 16,
  hosts: { regie },
  choices(w): Choice<Act>[] {
    const s = w.snapshots.regie as Snap | undefined;
    const out: Choice<Act>[] = [
      choice<Act>({ op: "poll" }),
      choice<Act>({ op: "scene", v: "A" }), choice<Act>({ op: "scene", v: "B" }),
      choice<Act>({ op: "mute", v: true }), choice<Act>({ op: "mute", v: false }),
    ];
    if (s && !s.inflight.length && !s.pending.length) out.push(choice<Act>({ op: "sync" }, 2));
    for (const r of s?.inflight ?? []) {
      if (!r.executed) out.push(choice<Act>({ op: "exec", n: r.n }, 2), choice<Act>({ op: "fail", n: r.n }));
      else out.push(choice<Act>({ op: "deliver", n: r.n }, 2));
    }
    return out;
  },
  act(w, a) { w.hosts.regie.send(a); },
  check(w) {
    const s = w.snapshots.regie as Snap;
    if (!s.synced || s.inflight.length || s.pending.length || !s.shown || s.shown.scene === null) return;
    assert(s.shown.scene === s.truth.scene, "scene-converges", `shown ${s.shown.scene}, server ${s.truth.scene}`);
    assert(s.shown.muted === s.truth.muted, "mute-converges", `shown ${s.shown.muted}, server ${s.truth.muted}`);
  },
});
