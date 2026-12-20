import test from 'node:test';
import assert from 'node:assert/strict';
import { QuestionPlayback } from '../src/product/questionPlayback.ts';

globalThis.window = globalThis;
function player() {
  const context = {
    currentTime: 1,
    createGain: () => ({connect(){},disconnect(){},gain:{cancelScheduledValues(){},setTargetAtTime(){}}}),
    createBuffer: (_channels, length, rate) => {
      const values = new Float32Array(length);
      return {getChannelData: () => values, sampleRate: rate, duration: length / rate};
    },
    createBufferSource: () => ({connect(){},start(){queueMicrotask(() => this.onended?.())},stop(){}}),
  };
  return new QuestionPlayback(context, {}, 3, () => {}, () => {});
}
function pcm(length) {
  const data = new Uint8Array(length);
  for (let i = 1; i < length; i += 2) data[i] = 4;
  return data;
}
test('complete audible PCM retained, partial sample and oversized audio never retained', async () => {
  for (const [bytes, retained, fails] of [[new Uint8Array(960), false, false], [pcm(960), true, false], [pcm(961), false, true], [pcm(2_000_002), false, false]]) {
    let saved;
    const run = player().play(async () => new Response(bytes), value => {saved = value});
    if (fails) await assert.rejects(run, /tts_incomplete_sample/); else await run;
    assert.equal(!!saved, retained);
    if (saved) assert.deepEqual(saved, bytes);
  }
});
test('an audible but too-short PCM response cannot be completed or cached', async () => {
  for (const length of [2, 958]) {
    let saved;
    const playback = player();
    await assert.rejects(playback.play(async () => new Response(pcm(length)), value => { saved = value; }), /tts_incomplete_audio/);
    assert.equal(saved, undefined);
    assert.equal(playback.stop('error').completed_chars, 0);
  }
  await assert.rejects(player().play(async () => new Response(pcm(958))), /tts_incomplete_audio/);
});
test('the minimum PCM length is counted across fragments and retained in full', async () => {
  let saved;
  const bytes = pcm(960);
  const body = new ReadableStream({start(controller) {
    controller.enqueue(bytes.slice(0, 101));
    controller.enqueue(bytes.slice(101));
    controller.close();
  }});
  await player().play(async () => new Response(body), value => { saved = value; });
  assert.deepEqual(saved, bytes);
});
test('stream failure after partial audible bytes never retains them', async () => {
  let saved;
  const body = new ReadableStream({start(controller) {
    controller.enqueue(pcm(200));
    setTimeout(() => controller.error(new Error('controlled disconnect')), 10);
  }});
  await assert.rejects(player().play(async () => new Response(body), value => {saved = value}), /controlled disconnect/);
  assert.equal(saved, undefined);
});
