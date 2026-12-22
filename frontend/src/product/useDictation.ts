import { onBeforeUnmount, ref } from 'vue';
import { tokenKey } from '../api';

/** 只把话变成字：边说边显示，停下时等最后一句转写回来再收尾。声音不留存。 */
export function useDictation(commit: (text: string) => void) {
  const live = ref(false);
  const opening = ref(false);
  const partial = ref('');
  const level = ref(0);
  const notice = ref('');
  const seconds = ref(0);
  let release: ((keep: boolean) => void) | undefined;
  let finishing: (() => void) | undefined;

  async function start() {
    if (live.value || opening.value) return;
    opening.value = true;
    notice.value = '';
    partial.value = '';
    seconds.value = 0;
    let context: AudioContext | undefined;
    let stream: MediaStream | undefined;
    let socket: WebSocket | undefined;
    let clock = 0;
    let ended = false;
    const end = (message = '') => {
      if (ended) return;
      ended = true;
      clearInterval(clock);
      if (partial.value) commit(partial.value);
      partial.value = '';
      level.value = 0;
      live.value = opening.value = false;
      if (message) notice.value = message;
      stream?.getTracks().forEach((track) => track.stop());
      void context?.close().catch(() => undefined);
      if (socket) {
        socket.onclose = socket.onmessage = null;
        socket.close();
      }
      release = finishing = undefined;
    };
    release = () => end();
    try {
      context = new AudioContext({ sampleRate: 16000 });
      await context.resume();
      await context.audioWorklet.addModule('/mic-stream.js');
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (ended) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      socket = new WebSocket(location.origin.replace(/^http/, 'ws') + '/api/studio/live/dictate');
      const wire = socket;
      const node = new AudioWorkletNode(context, 'lizhi-mic');
      const mute = context.createGain();
      mute.gain.value = 0;
      context.createMediaStreamSource(stream).connect(node);
      node.connect(mute).connect(context.destination);
      let talking = true;
      node.port.onmessage = ({ data }) => {
        if (wire.readyState !== WebSocket.OPEN || !live.value || !talking) return;
        level.value = Math.min(1, data.rms * 9);
        wire.send(data.pcm);
      };
      const slow = window.setTimeout(() => end('听写没有连上。可以重试，或直接打字。'), 12000);
      wire.onopen = () => wire.send(JSON.stringify({ token: localStorage.getItem(tokenKey), consent: true }));
      wire.onmessage = ({ data }) => {
        const message = JSON.parse(data) as { type: string; text?: string };
        if (message.type === 'ready') {
          clearTimeout(slow);
          opening.value = false;
          live.value = true;
          clock = window.setInterval(() => {
            if (++seconds.value >= 230) finishing?.();
          }, 1000);
        } else if (message.type === 'partial') partial.value = message.text || '';
        else if (message.type === 'final') {
          partial.value = '';
          if (message.text) commit(message.text);
        }
      };
      wire.onclose = (event) => {
        clearTimeout(slow);
        end(talking ? (event.code === 1013 ? '另一个页面正在听写，请先停下那边。' : '听写断开了，已经转成文字的都还在。') : '');
      };
      stream.getAudioTracks()[0].onended = () => end('麦克风断开了，已经转成文字的都还在。');
      finishing = () => {
        if (!talking) return;
        talking = false;
        level.value = 0;
        if (wire.readyState === WebSocket.OPEN) wire.send('stop');
        window.setTimeout(() => end(), 4500);
      };
    } catch (error) {
      end((error as DOMException)?.name === 'NotAllowedError' ? '浏览器没有允许使用麦克风。可以在地址栏旁边改回来，或直接打字。' : '麦克风没有连上。检查设备后重试，或直接打字。');
    }
  }
  const stop = () => (finishing ? finishing() : release?.(true));
  onBeforeUnmount(() => release?.(false));
  return { live, opening, partial, level, notice, seconds, start, stop };
}
