// CarPlay audio routing.
//
// The dongle sends PCM over USB (audioTransferMode off, the library
// default) as AudioData messages: decodeType says rate/channels, audioType
// says which stream (media, navigation prompt, Siri/call…). Two sinks:
//   PipewireOut   one `pacat` per stream into the default PipeWire sink —
//                 normally the Bluetooth A2DP link to the car
//   audioPacket() the same PCM framed for the browser (web/common/pcm-player.js)
import { spawn as nodeSpawn } from 'node:child_process';

/** 8-byte header + s16le PCM, see web/common/pcm-player.js. */
export function audioPacket({ channels, sampleRate, streamId, pcm }) {
  const header = Buffer.alloc(8);
  header.writeUInt8(0x02, 0);
  header.writeUInt8(channels, 1);
  header.writeUInt32LE(sampleRate, 2);
  header.writeUInt8(streamId & 0xff, 6);
  return Buffer.concat([header, Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength)]);
}

export class PipewireOut {
  constructor({ latencyMs = 60, idleMs = 8000, spawn = nodeSpawn, log = console } = {}) {
    this.latencyMs = latencyMs;
    this.idleMs = idleMs;
    this.spawn = spawn;
    this.log = log;
    this.streams = new Map();
    this._sweeper = setInterval(() => this.sweep(), 2000);
    this._sweeper.unref?.();
  }

  _open(key, rate, channels) {
    const args = ['--playback', '--raw', '--format=s16le', `--rate=${rate}`, `--channels=${channels}`,
      `--latency-msec=${this.latencyMs}`, '--client-name=maziX CarPlay', `--stream-name=CarPlay ${key}`];
    const proc = this.spawn('pacat', args, { stdio: ['pipe', 'ignore', 'pipe'] });
    const s = { proc, rate, channels, last: Date.now(), dead: false };
    proc.stdin.on('error', () => { s.dead = true; });
    proc.stderr?.on('data', (d) => this.log.warn?.(`pacat[${key}]: ${String(d).trim()}`));
    proc.on('error', (err) => { s.dead = true; this.log.warn?.(`pacat[${key}] failed: ${err.message}`); });
    proc.on('exit', () => { s.dead = true; });
    this.streams.set(key, s);
    return s;
  }

  write(key, { frequency, channel }, pcm) {
    let s = this.streams.get(key);
    if (s && (s.dead || s.rate !== frequency || s.channels !== channel)) {
      this._close(key);
      s = null;
    }
    s ??= this._open(key, frequency, channel);
    // Drop instead of buffering without bound if PipeWire stalls.
    if (s.proc.stdin.writableLength > 256 * 1024) return;
    s.proc.stdin.write(Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength));
    s.last = Date.now();
  }

  _close(key) {
    const s = this.streams.get(key);
    if (!s) return;
    this.streams.delete(key);
    try { s.proc.stdin.end(); } catch (_) { /* ignore */ }
    setTimeout(() => { if (!s.dead) s.proc.kill(); }, 1500).unref?.();
  }

  sweep(now = Date.now()) {
    for (const [key, s] of this.streams) if (now - s.last > this.idleMs) this._close(key);
  }

  close() {
    clearInterval(this._sweeper);
    for (const key of [...this.streams.keys()]) this._close(key);
  }
}
