#!/usr/bin/env node
/**
 * Builds the per-surah Uthmani text shown by Sada Screen (`/ecran`) from Tilawa's `ref-v3.json`, whose word
 * arrays are the ones Tilawa's 1-based `word` index points into. Words are copied as they are.
 *
 *   web/public/quran/<1..114>.json  { surah, name_ar, name_translit, ayahs: string[][] }
 *   web/public/quran/index.json     [{ surah, name_ar, name_translit, name_en, name_fr, ayah_count }]
 *   web/public/quran/NOTICE.md      attribution
 *   web/src/screen/quranVersion.ts  hash of those JSON files: the page asks for `<n>.json?v=<hash>`, which the
 *                                   back office lets browsers keep for a year
 *
 * Usage, from the repository root (the committed files only change when Tilawa's reference does):
 *   npm --prefix tools/tilawa ci
 *   node scripts/build-quran-asset.mjs
 */
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { gzipSync } from "node:zlib";

const ROOT = resolve(import.meta.dirname, "..");
const { values } = parseArgs({
  options: {
    ref: { type: "string", default: join(ROOT, "tools/tilawa/node_modules/@tilawa/core/assets/ref-v3.json") },
    surahs: { type: "string", default: join(ROOT, "sada/surahs.py") },
    out: { type: "string", default: join(ROOT, "web/public/quran") },
    version: { type: "string", default: join(ROOT, "web/src/screen/quranVersion.ts") },
  },
});

const NOTICE = `# Qur'an text

The Uthmani text in \`1.json\` to \`114.json\` is from the **Tanzil Project**, <https://tanzil.net>.
It is derived through the reference of [Tilawa](https://github.com/yazinsai/tilawa)
(\`@tilawa/core\` \`assets/ref-v3.json\`, MIT; "Tanzil Uthmani via quran-transcript 0.6.4"), so that
Tilawa's 1-based word index \`word\` is \`ayahs[ayah - 1][word - 1]\`.

Each word is reproduced verbatim from that reference. What the reference does not carry, and so these
files do not either: pause (waqf) signs, rub el hizb and sajdah signs, and the unnumbered basmala that
precedes surahs 2 to 114.

    Tanzil Quran Text
    Copyright (C) 2007-2021 Tanzil Project
    License: Creative Commons Attribution 3.0

    This copy of the Quran text is carefully produced, highly verified and continuously monitored
    by a group of specialists in Tanzil Project.

    TERMS OF USE:
    - Permission is granted to copy and distribute verbatim copies of this text,
      but CHANGING IT IS NOT ALLOWED.
    - This Quran text can be used in any website or application, provided that its source
      (Tanzil Project) is clearly indicated, and a link is made to tanzil.net to enable users
      to keep track of changes.
    - This copyright notice shall be included in all verbatim copies of the text, and shall be
      reproduced appropriately in all files derived from or containing substantial portion of
      this text.

Terms: <https://tanzil.net/docs/text_license>

Surah names come from \`sada/surahs.py\`.
`;

const ref = JSON.parse(await readFile(values.ref, "utf8"));
if (ref.version !== "ref-v3" || ref.ayahs.length !== 6236) {
  throw new Error(`unexpected reference: ${ref.version}, ${ref.ayahs?.length} ayahs`);
}

// Rows of `SURAHS`: (number, arabic, transliteration, english, french, ayah count).
const quoted = String.raw`("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')`;
const row = new RegExp(String.raw`\(\s*(\d+),\s*${quoted},\s*${quoted},\s*${quoted},\s*${quoted},\s*(\d+),?\s*\)`, "g");
const unquote = (s) => s.slice(1, -1).replace(/\\(.)/g, "$1");
const names = [...(await readFile(values.surahs, "utf8")).matchAll(row)].map((m) => ({
  surah: Number(m[1]),
  name_ar: unquote(m[2]),
  name_translit: unquote(m[3]),
  name_en: unquote(m[4]),
  name_fr: unquote(m[5]),
  ayah_count: Number(m[6]),
}));
if (names.length !== 114) throw new Error(`expected 114 surahs in ${values.surahs}, read ${names.length}`);

await mkdir(values.out, { recursive: true });
let words = 0;
let raw = 0;
let gzip = 0;
const hash = createHash("sha256");
const write = async (name, data) => {
  const bytes = Buffer.from(JSON.stringify(data));
  hash.update(`${name}\n`).update(bytes);
  raw += bytes.length;
  gzip += gzipSync(bytes).length;
  await writeFile(join(values.out, name), bytes);
};

for (const meta of names) {
  const entries = ref.ayahs.filter((a) => a.s === meta.surah);
  if (entries.length !== meta.ayah_count || entries.some((a, i) => a.a !== i + 1 || a.w.length === 0)) {
    throw new Error(`surah ${meta.surah}: ayahs do not match ${values.surahs}`);
  }
  words += entries.reduce((n, a) => n + a.w.length, 0);
  const { surah, name_ar, name_translit } = meta;
  await write(`${surah}.json`, { surah, name_ar, name_translit, ayahs: entries.map((a) => a.w) });
}
await write("index.json", names);
await writeFile(join(values.out, "NOTICE.md"), NOTICE);
const version = hash.digest("hex").slice(0, 12);
await writeFile(
  values.version,
  `// Written by scripts/build-quran-asset.mjs: do not edit.\nexport const QURAN_ASSET_VERSION = "${version}";\n`,
);

console.log(`114 surahs, 6236 ayahs, ${words} words`);
console.log(`115 JSON files: ${raw} B raw, ${gzip} B gzip (sum of per-file responses)`);
