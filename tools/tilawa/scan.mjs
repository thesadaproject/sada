#!/usr/bin/env node
/**
 * Offline Qur'an recitation scanner for Sadā's post-live pipeline.
 *
 * Reads a 16 kHz mono PCM WAV, streams it through Tilawa (`@tilawa/core/node`) in
 * 4800-sample (300 ms) chunks in free-recitation mode, applies spike-validated smoothing,
 * and prints one JSON document to stdout:
 *   { model: { id, version, tier, backend }, duration: <seconds>, runs: [{ surah, ayah, start, end, confidence, events }] }
 *
 * Usage:
 *   node scan.mjs <wav-path> [--cache-dir <dir>]
 */

import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const CHUNK_SAMPLES = 4800; // 300 ms at 16 kHz
const MIN_CONFIDENCE = 0.55;
const MIN_EVENTS = 2;
const MIN_JUMP_PERSIST_MS = 4000;
const SAME_AYAH_SPLIT_GAP_MS = 20000;
const ADJACENT_MAX_GAP_MS = 15000;
const REMERGE_GAP_MS = 4000;

function isAdjacent(prev, cur) {
  return (
    cur.surah === prev.surah &&
    cur.ayah >= prev.ayah &&
    cur.ayah <= prev.ayah + 2 &&
    cur.startMs - prev.endMs <= ADJACENT_MAX_GAP_MS
  );
}

/**
 * Smooth raw Tilawa session events into clean ayah runs (in seconds).
 *
 * Rules (validated against mosque PA, Warsh, Haramain, and phone recordings):
 *  1. Keep only `position` events in `locked` state with top observation confidence >= 0.55.
 *  2. Group consecutive events for the same (surah, ayah) (splitting across > 8 s gaps).
 *  3. Drop runs with fewer than 2 qualifying events; run end = last qualifying event time.
 *  4. Drop non-adjacent jumps that do not persist for at least 4 s (measured over the contiguous
 *     adjacent chain of the jump so genuine transitions into a new surah starting with a short
 *     ayah are preserved).
 */
export function smoothEvents(events) {
  const rawRuns = [];
  for (const e of events) {
    if (!e || e.type !== "position" || e.state !== "locked") continue;
    const best = e.observed?.[0];
    if (!best?.word) continue;
    const conf = Number(best.confidence);
    if (!Number.isFinite(conf) || conf < MIN_CONFIDENCE) continue;
    const { surah, ayah } = best.word;
    const t = Number(e.timeMs);
    if (!Number.isFinite(t)) continue;

    const last = rawRuns.at(-1);
    if (
      last &&
      last.surah === surah &&
      last.ayah === ayah &&
      t - last.endMs <= SAME_AYAH_SPLIT_GAP_MS
    ) {
      last.endMs = Math.max(last.endMs, t);
      last.events += 1;
      last.confSum += conf;
    } else {
      rawRuns.push({ surah, ayah, startMs: t, endMs: t, events: 1, confSum: conf });
    }
  }

  const qualified = rawRuns.filter((r) => r.events >= MIN_EVENTS);
  if (qualified.length === 0) return [];

  // Group into adjacent chains so a real transition to a new surah starting with a short ayah
  // (e.g. 1:3 or 53:1 followed immediately by 1:4..1:7 / 53:2..) is evaluated as one jump.
  const chains = [];
  for (const run of qualified) {
    const cur = chains.at(-1);
    if (cur && isAdjacent(cur.at(-1), run)) {
      cur.push(run);
    } else {
      chains.push([run]);
    }
  }

  const kept = [];
  for (let i = 0; i < chains.length; i++) {
    const chain = chains[i];
    const durationMs = chain.at(-1).endMs - chain[0].startMs;
    const prev = kept.at(-1);
    if (prev && !isAdjacent(prev, chain[0])) {
      if (durationMs < MIN_JUMP_PERSIST_MS) continue;
    } else if (!prev && chains.length > 1 && chain.length === 1 && durationMs < MIN_JUMP_PERSIST_MS) {
      // Drop isolated sub-4s false lock at startup when other recitation follows.
      continue;
    }

    for (const run of chain) {
      const last = kept.at(-1);
      if (
        last &&
        last.surah === run.surah &&
        last.ayah === run.ayah &&
        run.startMs - last.endMs <= REMERGE_GAP_MS
      ) {
        last.endMs = Math.max(last.endMs, run.endMs);
        last.events += run.events;
        last.confSum += run.confSum;
      } else {
        kept.push({ ...run });
      }
    }
  }

  return kept.map((r) => ({
    surah: r.surah,
    ayah: r.ayah,
    start: Number((r.startMs / 1000).toFixed(3)),
    end: Number((r.endMs / 1000).toFixed(3)),
    confidence: Number((r.confSum / r.events).toFixed(4)),
    events: r.events,
  }));
}

function parseArgs(argv) {
  let wavPath = null;
  let cacheDir = process.env.TILAWA_CACHE_DIR || null;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--cache-dir") {
      cacheDir = argv[++i] || null;
      if (!cacheDir) throw new Error("--cache-dir requires a directory argument");
    } else if (a.startsWith("--cache-dir=")) {
      cacheDir = a.slice("--cache-dir=".length) || null;
    } else if (a.startsWith("-")) {
      throw new Error(`unknown option: ${a}`);
    } else if (!wavPath) {
      wavPath = a;
    } else if (!cacheDir) {
      cacheDir = a;
    } else {
      throw new Error(`unexpected argument: ${a}`);
    }
  }
  if (!wavPath) throw new Error("usage: node scan.mjs <wav-path> [--cache-dir <dir>]");
  return { wavPath: resolve(wavPath), cacheDir: cacheDir ? resolve(cacheDir) : undefined };
}

async function main() {
  // Disable telemetry before importing @tilawa/core/node.
  process.env.TILAWA_TELEMETRY = "0";
  const { wavPath, cacheDir } = parseArgs(process.argv.slice(2));
  if (cacheDir) await mkdir(cacheDir, { recursive: true });

  const { createTilawa, readWav } = await import("@tilawa/core/node");
  const { samples, sampleRate } = await readWav(wavPath);
  const duration = Number((samples.length / sampleRate).toFixed(3));

  const tilawa = await createTilawa({
    telemetry: false,
    ...(cacheDir ? { cacheDir } : {}),
  });

  const events = [];
  const session = tilawa.startFreeRecitation();
  const unsub = session.subscribe((e) => {
    if (e && e.type === "position") events.push(e);
  });

  try {
    for (let i = 0; i < samples.length; i += CHUNK_SAMPLES) {
      await session.pushAudio(samples.subarray(i, i + CHUNK_SAMPLES), sampleRate);
    }
    await session.end();
  } finally {
    unsub();
    session.dispose();
    await tilawa.dispose();
  }

  const m = tilawa.model || {};
  const output = {
    model: {
      id: m.id ?? null,
      version: m.version ?? null,
      tier: m.tier ?? null,
      backend: m.backend ?? null,
    },
    duration,
    runs: smoothEvents(events),
  };
  process.stdout.write(JSON.stringify(output) + "\n");
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main().catch((err) => {
    const msg = err instanceof Error ? err.message : String(err);
    process.stderr.write(`tilawa scan error: ${msg}\n`);
    process.exit(1);
  });
}
