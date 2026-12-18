// node --experimental-strip-types frontend/tests/voice-echo-replay.mjs <双轨材料> <安装了Vosk的Python路径> <中文模型目录>
// 使用同一采样时钟的原始录音，不把扬声器与独立麦克风假定为同步设备。
// 与paired-voice-turn.mjs读取冻结回调不同，此处两臂都重新解码，逐条事件可能有差异。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { EchoReference } from '../src/echoReference.ts';
import { VoiceTurn } from '../src/product/voiceTurn.ts';

const [root, python, model] = process.argv.slice(2);
assert.ok(model, '参数应为双轨证据目录、Python路径和中文Vosk模型目录');
const clips = JSON.parse(fs.readFileSync(path.join(root, 'mic/clips.json'), 'utf8'));

// 只经过本机子进程管道，不写出音频、转写或个人标签。按原64ms时基解码增量事件。
const decoder = String.raw`
import base64, json, os, re, sys, vosk
os.chdir(os.path.dirname(sys.argv[1]))
vosk.SetLogLevel(-1)
model = vosk.Model(os.path.basename(sys.argv[1]))
for data in sys.stdin.buffer:
    pcm = base64.b64decode(data)
    rec = vosk.KaldiRecognizer(model, 16000)
    rec.SetWords(True)
    events, parts, partial = [], [], None
    for i in range(0, len(pcm), 2048):
        block = pcm[i:i+2048]
        final = bool(rec.AcceptWaveform(block))
        row = json.loads(rec.Result() if final else rec.PartialResult())
        text = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', row.get('text' if final else 'partial', '')).strip()
        if text and (final or text != partial):
            events.append([round((i + len(block)) / 32), text, final])
        if final:
            parts.append(text)
        partial = None if final else text
    parts.append(json.loads(rec.FinalResult()).get('text', ''))
    print(json.dumps([events, ''.join(parts)]), flush=True)
`;

function pcm(track, id) {
  assert.match(id, /^[A-Za-z0-9-]+$/);
  const wav = fs.readFileSync(path.join(root, track, 'wav', id + '-mic.wav'));
  assert.equal(wav.toString('ascii', 36, 40), 'data');
  assert.equal(wav.readUInt32LE(24), 16000);
  assert.equal(wav.readUInt16LE(22), 1);
  assert.equal(wav.readUInt16LE(34), 16);
  return wav.subarray(44);
}

function subtract(mic, far) {
  assert.equal(mic.length, far.length);
  const out = Buffer.alloc(mic.length);
  const filter = new EchoReference();
  const frame = (buf, offset) => Float32Array.from({ length: 1024 }, (_, i) =>
    offset + i * 2 < buf.length ? buf.readInt16LE(offset + i * 2) / 32768 : 0);
  for (let n = 0; n < mic.length; n += 2048) {
    const { samples } = filter.clean(frame(mic, n), frame(far, n));
    for (let j = 0; j < 1024 && n + j * 2 < mic.length; ++j) {
      out.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(32768 * samples[j]))), n + j * 2);
    }
  }
  return out;
}

function decide(events, cutoff) {
  const turn = new VoiceTurn();
  for (const [ms, text, final] of events) {
    if (ms >= cutoff) break;
    const action = turn.receive({ type: final ? 'final' : 'partial', text }, true, false);
    if (action?.interrupt) return ms;
  }
  return null;
}

function edits(a, b) {
  let prev = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (const x of a) {
    const next = [prev[0] + 1];
    for (let i = 0; i < b.length; ++i) {
      next.push(Math.min(prev[i + 1] + 1, next[i] + 1, prev[i] + (x !== b[i])));
    }
    prev = next;
  }
  return prev[b.length];
}

function tally(rows) {
  let early = 0, falseStops = 0, timely = 0, missed = 0, premature = 0, editsInFull = 0, charsInFull = 0;
  const han = (s) => s.replace(/\{[^}]*\}|<[^>]*>/g, '').replace(/[^\u3400-\u9fff]/g, '');
  for (const { clip, ms, text } of rows) {
    if (ms !== null && ms < 1100) ++early;
    if (clip.label === 'hold') {
      if (ms !== null) ++falseStops;
    } else if (clip.on_ms < clip.cutoff_ms) {
      if (ms === null) ++missed;
      else if (ms < clip.on_ms) ++premature;
      else ++timely;
    }
    if (clip.end - clip.start <= 3 && clip.label !== 'hold') {
      const ref = han(clip.participant);
      editsInFull += edits(ref, han(text));
      charsInFull += ref.length;
    }
  }
  return { early, falseStops, timely, missed, premature, editsInFull, charsInFull };
}

async function run(track) {
  const process = spawn(python, ['-I', '-B', '-X', 'utf8', '-u', '-c', decoder, path.resolve(model)], {
    windowsHide: true, stdio: ['pipe', 'pipe', 'inherit'],
  });
  const output = createInterface({ input: process.stdout })[Symbol.asyncIterator]();
  const raw = [], filtered = [];
  try {
    for (const clip of clips) {
      const near = pcm(track, clip.id);
      for (const [rows, data] of [[raw, near], [filtered, subtract(near, pcm('far', clip.id))]]) {
        process.stdin.write(data.toString('base64') + '\n');
        const reply = await output.next();
        assert.ok(!reply.done, 'Vosk stopped unexpectedly');
        const [events, text] = JSON.parse(reply.value);
        rows.push({ clip, text, ms: decide(events, clip.cutoff_ms) });
      }
    }
  } finally {
    process.stdin.end();
  }
  console.log(track, 'segments', raw.length);
  console.table({ raw: tally(raw), filtered: tally(filtered) });
}

await Promise.all(['mic', 'stress/mic'].map(run));
