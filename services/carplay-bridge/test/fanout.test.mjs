import { test } from 'node:test';
import assert from 'node:assert/strict';
import { VideoFanout } from '../lib/fanout.mjs';
import { NAL, nalUnits, withStartCode, concatBytes } from '../lib/h264.js';

const SPS = new Uint8Array([0x67, 0x42, 0xc0, 0x1f]);
const PPS = new Uint8Array([0x68, 0xce, 0x3c, 0x80]);
const keyWithParams = concatBytes(withStartCode(SPS), withStartCode(PPS), withStartCode(new Uint8Array([0x65, 0x88])));
const keyBare = withStartCode(new Uint8Array([0x65, 0x99]));
const delta = withStartCode(new Uint8Array([0x41, 0x9a]));

function viewer({ buffered = 0 } = {}) {
  return { sent: [], buffered, bufferedAmount() { return this.buffered; }, sendVideo(u8, key) { this.sent.push({ u8, key }); } };
}

test('new viewer waits for a keyframe', () => {
  let asks = 0;
  const f = new VideoFanout({ requestKeyframe: () => { asks += 1; } });
  const v = viewer();
  f.add(v);
  assert.equal(asks, 1, 'joining asks the source for an IDR');
  f.push(delta);
  assert.equal(v.sent.length, 0);
  f.push(keyWithParams);
  f.push(delta);
  assert.deepEqual(v.sent.map((s) => s.key), [true, false]);
});

test('cached SPS/PPS are prepended to a bare IDR for a late joiner', () => {
  const f = new VideoFanout();
  f.push(keyWithParams);            // caches parameter sets
  const v = viewer();
  f.add(v);
  f.push(keyBare);
  assert.equal(v.sent.length, 1);
  const types = nalUnits(v.sent[0].u8).map((n) => n.type);
  assert.deepEqual(types, [NAL.SPS, NAL.PPS, NAL.IDR]);
});

test('slow viewer is paused until the next keyframe, fast one keeps going', () => {
  let asks = 0;
  const f = new VideoFanout({ requestKeyframe: () => { asks += 1; }, maxBuffered: 1000, keyframeGapMs: 0 });
  const fast = viewer();
  const slow = viewer();
  f.add(fast);
  f.add(slow);
  f.push(keyWithParams);
  slow.buffered = 5000;
  f.push(delta);
  f.push(delta);
  slow.buffered = 0;
  f.push(delta);                     // still waiting for an IDR
  f.push(keyBare);
  assert.equal(fast.sent.length, 5);
  assert.deepEqual(slow.sent.map((s) => s.key), [true, true]);
  assert.ok(asks >= 3);
});

test('resync forces a keyframe request even inside the rate limit', () => {
  let asks = 0;
  const f = new VideoFanout({ requestKeyframe: () => { asks += 1; }, keyframeGapMs: 60_000 });
  const v = viewer();
  f.add(v);
  f.push(keyWithParams);
  f.resync(v);
  f.push(delta);
  assert.equal(asks, 2);
  assert.equal(v.sent.length, 1);
});
