// node --experimental-strip-types frontend/tests/paired-voice-turn.mjs <本机双轨证据目录>
// 仅打印聚合统计。复用历史Vosk增量回调，不能据此推断云听写或真实设备表现。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { VoiceTurn } from '../src/product/voiceTurn.ts';
import { isAcknowledgement } from '../src/voiceFloor.ts';

const root = process.argv[2];
assert.ok(root, '请传入已在本地的双轨证据目录');
const clips = JSON.parse(fs.readFileSync(path.join(root, 'mic/clips.json'), 'utf8'));
assert.equal(new Set(clips.map((c) => c.id)).size, clips.length);

// 当前入口每80ms上送一帧，不能把老版64ms特征直接连续计三次。
function legacyEnergy(wav, cutoff) {
  assert.equal(wav.toString('ascii', 0, 4), 'RIFF');
  assert.equal(wav.readUInt16LE(20), 1);
  assert.equal(wav.readUInt16LE(22), 1);
  assert.equal(wav.readUInt32LE(24), 16000);
  assert.equal(wav.readUInt16LE(34), 16);
  assert.equal(wav.toString('ascii', 36, 40), 'data');
  let active = 0;
  for (let ms = 80; ms < cutoff && 44 + ms * 32 <= wav.length; ms += 80) {
    let energy = 0;
    for (let offset = 44 + (ms - 80) * 32; offset < 44 + ms * 32; offset += 2) {
      energy += (wav.readInt16LE(offset) / 32768) ** 2;
    }
    active = Math.sqrt(energy / 1280) > 0.018 ? active + 1 : 0;
    if (active >= 3) return ms;
  }
  return null;
}

function replay(wav, events, cutoff) {
  const turn = new VoiceTurn();
  const times = { legacy: legacyEnergy(wav, cutoff), first: null, current: null };
  let id = 1;
  for (const [ms, text, final] of events) {
    if (ms >= cutoff) break;
    if (!text) continue;
    // 7771b2e使用音量或首次非附和转写。db301f8仅在非附和转写时停播。
    if (!/^(嗯+|哦|对|好)[，。！？]*$/.test(text)) times.legacy = Math.min(times.legacy ?? ms, ms);
    if (!isAcknowledgement(text)) times.first ??= ms;
    const decision = turn.receive({ type: final ? 'final' : 'partial', text, id: String(id) }, true, false);
    if (decision?.interrupt) times.current ??= ms;
    if (final) ++id;
  }
  return times;
}

function summarize(rows, arm) {
  const delay = [];
  let early = 0, before = 0, falseStop = 0, missed = 0;
  for (const { clip, times } of rows) {
    const ms = times[arm];
    if (ms !== null && ms < 1100) ++early;
    if (clip.label === 'hold') {
      if (ms !== null) ++falseStop;
    } else if (clip.on_ms < clip.cutoff_ms) {
      if (ms === null) ++missed;
      else if (ms < clip.on_ms) ++before;
      else delay.push(ms - clip.on_ms);
    }
  }
  delay.sort((a, b) => a - b);
  const percentile = (p) => delay[Math.ceil(delay.length * p) - 1] ?? null;
  return { early, falseStop, before, missed, timely: delay.length, p50: percentile(0.5), p95: percentile(0.95) };
}

for (const track of ['mic', 'stress/mic']) {
  const dir = path.join(root, track);
  const decoded = fs.readFileSync(path.join(dir, 'decode.jsonl'), 'utf8');
  const events = new Map(decoded.trim().split(/\r?\n/).map((line) => {
    const row = JSON.parse(line);
    return [row.id, row.events];
  }));
  assert.equal(events.size, clips.length);
  const hash = createHash('sha256').update(JSON.stringify(clips)).update(decoded);
  const rows = clips.map((clip) => {
    assert.match(clip.id, /^[A-Za-z0-9-]+$/);
    const wav = fs.readFileSync(path.join(dir, 'wav', clip.id + '-mic.wav'));
    hash.update(wav);
    return { clip, times: replay(wav, events.get(clip.id), clip.cutoff_ms) };
  });
  console.log({
    track, inputSha256: hash.digest('hex'), clips: clips.length,
    speakers: new Set(clips.map((c) => c.speaker)).size,
    holds: clips.filter((c) => c.label === 'hold').length,
    eligible: clips.filter((c) => c.label !== 'hold' && c.on_ms < c.cutoff_ms).length,
  });
  console.table(Object.fromEntries(Object.keys(rows[0].times).map((key) => [key, summarize(rows, key)])));
  for (const baseline of ['legacy', 'first']) {
    const coupled = { gained: 0, lost: 0, kept: 0, neither: 0 };
    for (const { clip, times } of rows) {
      if (clip.label === 'hold' || clip.on_ms >= clip.cutoff_ms) continue;
      const hit = (ms) => ms !== null && ms >= clip.on_ms;
      if (hit(times[baseline])) ++coupled[hit(times.current) ? 'kept' : 'lost'];
      else ++coupled[hit(times.current) ? 'gained' : 'neither'];
    }
    console.log('timely compared with', baseline, coupled);
  }
}
