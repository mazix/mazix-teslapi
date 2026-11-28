// End-to-end: run bridge.mjs in demo mode (no dongle) and talk to it like
// the CarPlay page does.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import WebSocket from 'ws';
import { NAL, nalUnits } from '../lib/h264.js';

const here = dirname(fileURLToPath(import.meta.url));

function hasFfmpeg() {
  try { execFileSync('ffmpeg', ['-version'], { stdio: 'ignore' }); return true; } catch (_) { return false; }
}

function freePort() {
  return new Promise((resolve) => {
    const s = createServer();
    s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
  });
}

test('demo bridge streams keyframe-first video and accepts touch', { skip: !hasFfmpeg() && 'ffmpeg not installed', timeout: 30000 }, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'mzx-bridge-'));
  const clip = join(dir, 'demo.h264');
  execFileSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
    'testsrc2=size=640x360:rate=30', '-frames:v', '90', '-c:v', 'libx264', '-g', '30',
    '-bf', '0', '-pix_fmt', 'yuv420p', '-f', 'h264', clip]);

  const port = await freePort();
  const proc = spawn(process.execPath, [join(here, '..', 'bridge.mjs')], {
    env: { ...process.env, CARPLAY_DEMO_FILE: clip, CARPLAY_PORT: String(port), CARPLAY_AUDIO: 'off' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let output = '';
  proc.stdout.on('data', (d) => { output += d; });
  proc.stderr.on('data', (d) => { output += d; });

  try {
    await waitFor(() => output.includes('listening on'), 5000, () => output);

    const st = await (await fetch(`http://127.0.0.1:${port}/status`)).json();
    assert.equal(st.dongle, 'demo');
    assert.equal(st.badge.level, 'ok');

    // Join mid-stream: the first video message must be a keyframe with SPS.
    await new Promise((r) => setTimeout(r, 400));
    const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
    const msgs = [];
    ws.on('message', (data, isBinary) => msgs.push({ data, isBinary }));
    await new Promise((resolve, reject) => { ws.once('open', resolve); ws.once('error', reject); });
    await waitFor(() => msgs.filter((m) => m.isBinary).length >= 10, 8000, () => `${msgs.length} msgs`);

    assert.equal(msgs[0].isBinary, false);
    assert.equal(JSON.parse(msgs[0].data).type, 'status');
    const video = msgs.filter((m) => m.isBinary);
    const first = video[0].data;
    assert.equal(first[0], 0x01);
    assert.equal(first[1], 0x01, 'first frame flagged as keyframe');
    const types = nalUnits(new Uint8Array(first.subarray(2))).map((n) => n.type);
    assert.ok(types.includes(NAL.SPS) && types.includes(NAL.IDR), `got NAL types ${types}`);

    ws.send(JSON.stringify({ type: 'touch', action: 'down', x: 0.25, y: 0.5 }));
    ws.send(JSON.stringify({ type: 'touch', action: 'up', x: 0.25, y: 0.5 }));
    ws.send(JSON.stringify({ type: 'touch', action: 'down', x: 7, y: 0.5 }));   // out of range: ignored
    await waitFor(() => (output.match(/demo touch/g) || []).length >= 2, 3000, () => output);
    assert.equal((output.match(/demo touch/g) || []).length, 2);
    ws.close();
  } finally {
    proc.kill('SIGTERM');
    await new Promise((r) => proc.once('exit', r));
  }
});

async function waitFor(cond, ms, info) {
  const t0 = Date.now();
  while (!cond()) {
    if (Date.now() - t0 > ms) throw new Error(`timeout: ${info()}`);
    await new Promise((r) => setTimeout(r, 50));
  }
}
