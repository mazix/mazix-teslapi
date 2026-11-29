import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import {
  NAL, nalUnits, avcCodecString, getNal, isKeyframe, splitAccessUnits, withStartCode, concatBytes,
} from '../lib/h264.js';

const sps = new Uint8Array([0x67, 0x64, 0x00, 0x28, 0xac, 0xd9]);
const pps = new Uint8Array([0x68, 0xeb, 0xe3, 0xcb]);
const idr = new Uint8Array([0x65, 0x88, 0x84, 0x00, 0x33]);
const slice = new Uint8Array([0x41, 0x9a, 0x02, 0x04]);

test('nalUnits handles 3/4-byte start codes and trailing zeros', () => {
  const buf = concatBytes(
    new Uint8Array([0, 0, 0, 1]), sps,
    new Uint8Array([0, 0, 1]), pps, new Uint8Array([0, 0]),
    new Uint8Array([0, 0, 0, 1]), idr,
  );
  const nals = nalUnits(buf);
  assert.deepEqual(nals.map((n) => n.type), [NAL.SPS, NAL.PPS, NAL.IDR]);
  assert.deepEqual([...buf.subarray(nals[1].start, nals[1].end)], [...pps]);
  assert.deepEqual([...buf.subarray(nals[2].start, nals[2].end)], [...idr]);
});

test('codec string comes from profile / constraints / level', () => {
  assert.equal(avcCodecString(sps), 'avc1.640028');
  assert.equal(avcCodecString(new Uint8Array([0x67, 0x42, 0xc0, 0x1f])), 'avc1.42c01f');
  assert.equal(avcCodecString(null), null);
});

test('keyframe detection and getNal', () => {
  const key = concatBytes(withStartCode(sps), withStartCode(pps), withStartCode(idr));
  assert.ok(isKeyframe(key));
  assert.ok(!isKeyframe(withStartCode(slice)));
  assert.deepEqual([...getNal(key, NAL.SPS)], [...sps]);
});

test('splitAccessUnits on a real x264 stream', { skip: !hasFfmpeg() && 'ffmpeg not installed' }, () => {
  const dir = mkdtempSync(join(tmpdir(), 'mzx-h264-'));
  const file = join(dir, 'clip.h264');
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
    'testsrc2=size=320x180:rate=30', '-frames:v', '30', '-c:v', 'libx264', '-g', '10',
    '-bf', '0', '-pix_fmt', 'yuv420p', '-f', 'h264', file]);
  const units = splitAccessUnits(new Uint8Array(readFileSync(file)));
  assert.equal(units.length, 30);
  const keys = units.map((u, i) => (isKeyframe(u) ? i : -1)).filter((i) => i >= 0);
  assert.deepEqual(keys, [0, 10, 20]);
  assert.ok(getNal(units[0], NAL.SPS), 'first unit carries SPS');
  assert.match(avcCodecString(getNal(units[0], NAL.SPS)), /^avc1\.[0-9a-f]{6}$/);
});

function hasFfmpeg() {
  try { execFileSync('ffmpeg', ['-version'], { stdio: 'ignore' }); return true; } catch (_) { return false; }
}
