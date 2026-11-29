// maziX TeslaPI — PCM over WebSocket → Web Audio.
//
// Wire format shared by mazix-hdmi-stream and mazix-carplay-bridge:
//   byte 0      0x02 (audio)
//   byte 1      channel count (1|2)
//   bytes 2..5  sample rate, uint32 little-endian
//   byte 6      stream id (CarPlay audioType; 0 for HDMI)
//   byte 7      reserved
//   bytes 8..   interleaved signed 16-bit little-endian PCM
//
// Each stream id gets its own playback cursor so CarPlay navigation prompts
// can overlap music. Chunks are scheduled `latency` seconds ahead; if the
// network stalls we re-anchor instead of playing a growing backlog late.

export const AUDIO_KIND = 0x02;

export function parseAudioPacket(buf) {
  const dv = new DataView(buf);
  const channels = dv.getUint8(1);
  const sampleRate = dv.getUint32(2, true);
  const streamId = dv.getUint8(6);
  const pcm = new Int16Array(buf, 8, (buf.byteLength - 8) >> 1);
  return { channels, sampleRate, streamId, pcm };
}

export class PcmPlayer {
  constructor({ latency = 0.12, maxBacklog = 0.6 } = {}) {
    this.latency = latency;
    this.maxBacklog = maxBacklog;
    this.ctx = null;
    this.gain = null;
    this.cursors = new Map();
  }

  get running() { return !!this.ctx && this.ctx.state === 'running'; }

  /** Must be called from a user gesture (autoplay policy). */
  async unlock() {
    if (!this.ctx) {
      this.ctx = new AudioContext({ latencyHint: 'interactive' });
      this.gain = this.ctx.createGain();
      this.gain.connect(this.ctx.destination);
    }
    if (this.ctx.state !== 'running') await this.ctx.resume();
    return this.running;
  }

  push({ channels, sampleRate, streamId, pcm }) {
    if (!this.running || !pcm.length || !channels) return;
    const frames = Math.floor(pcm.length / channels);
    const buffer = this.ctx.createBuffer(channels, frames, sampleRate);
    for (let c = 0; c < channels; c++) {
      const out = buffer.getChannelData(c);
      for (let i = 0, j = c; i < frames; i++, j += channels) out[i] = pcm[j] / 32768;
    }

    const now = this.ctx.currentTime;
    let next = this.cursors.get(streamId) ?? 0;
    if (next < now + 0.01) next = now + this.latency;        // underrun → re-anchor
    else if (next > now + this.maxBacklog) return;            // backlog → drop chunk

    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.gain);
    src.start(next);
    this.cursors.set(streamId, next + buffer.duration);
  }
}
