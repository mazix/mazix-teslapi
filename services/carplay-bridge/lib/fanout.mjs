// Per-viewer gating for one live H.264 stream.
//
// A browser decoder can only start on an IDR frame and needs SPS/PPS first.
// The dongle sends parameter sets with (most) IDRs, but not always, so we
// keep the latest ones and prepend them when a viewer starts on an IDR that
// lacks them. Viewers that fall behind (socket buffer above `maxBuffered`)
// are paused until the next IDR instead of building up latency, and the
// dongle is asked for a fresh IDR (rate-limited).
import { NAL, nalUnits, withStartCode, concatBytes } from './h264.js';

export class VideoFanout {
  /**
   * @param {object} opts
   * @param {() => void} opts.requestKeyframe  ask the source for an IDR
   * @param {number} [opts.maxBuffered]         bytes queued per viewer before skipping
   * @param {number} [opts.keyframeGapMs]       min gap between IDR requests
   */
  constructor({ requestKeyframe = () => {}, maxBuffered = 1024 * 1024, keyframeGapMs = 500 } = {}) {
    this.viewers = new Set();
    this.requestKeyframe = requestKeyframe;
    this.maxBuffered = maxBuffered;
    this.keyframeGapMs = keyframeGapMs;
    this.sps = null;
    this.pps = null;
    this.frames = 0;
    this._lastAsk = 0;
  }

  /** viewer: { bufferedAmount(): number, sendVideo(u8: Uint8Array, key: boolean): void } */
  add(viewer) {
    viewer.needKey = true;
    this.viewers.add(viewer);
    this.askKeyframe(true);
  }

  remove(viewer) {
    this.viewers.delete(viewer);
  }

  /** The viewer's decoder was reset: hold it until the next IDR. */
  resync(viewer) {
    viewer.needKey = true;
    this.askKeyframe(true);
  }

  askKeyframe(force = false) {
    const now = Date.now();
    if (!force && now - this._lastAsk < this.keyframeGapMs) return;
    this._lastAsk = now;
    try { this.requestKeyframe(); } catch (_) { /* source not ready */ }
  }

  /** Push one access unit (Annex-B). Returns whether it was a keyframe. */
  push(au) {
    let key = false;
    let hasSps = false;
    let hasPps = false;
    for (const n of nalUnits(au)) {
      if (n.type === NAL.IDR) key = true;
      else if (n.type === NAL.SPS) { hasSps = true; this.sps = au.slice(n.start, n.end); }
      else if (n.type === NAL.PPS) { hasPps = true; this.pps = au.slice(n.start, n.end); }
    }
    this.frames += 1;

    let primed = null;   // IDR with cached SPS/PPS prepended, built once per frame
    for (const v of this.viewers) {
      if (v.bufferedAmount() > this.maxBuffered) {
        v.needKey = true;
        this.askKeyframe();
        continue;
      }
      if (v.needKey) {
        if (!key) continue;
        if (!(hasSps && hasPps) && this.sps && this.pps) {
          primed ??= concatBytes(withStartCode(this.sps), withStartCode(this.pps), au);
          v.sendVideo(primed, true);
        } else {
          v.sendVideo(au, true);
        }
        v.needKey = false;
      } else {
        v.sendVideo(au, key);
      }
    }
    return key;
  }
}
