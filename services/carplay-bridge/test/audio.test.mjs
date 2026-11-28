import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import { audioPacket, PipewireOut } from '../lib/audio.mjs';

test('audioPacket header matches web/common/pcm-player.js', () => {
  const pcm = new Int16Array([1, -1, 32767, -32768]);
  const p = audioPacket({ channels: 2, sampleRate: 44100, streamId: 3, pcm });
  assert.equal(p[0], 0x02);
  assert.equal(p[1], 2);
  assert.equal(p.readUInt32LE(2), 44100);
  assert.equal(p[6], 3);
  assert.equal(p.length, 8 + 8);
  assert.equal(p.readInt16LE(8 + 4), 32767);
});

function fakeSpawn(calls) {
  return (cmd, args) => {
    const proc = new EventEmitter();
    proc.stdin = new PassThrough();
    proc.stderr = new PassThrough();
    proc.written = [];
    proc.stdin.on('data', (d) => proc.written.push(d));
    proc.killed = false;
    proc.kill = () => { proc.killed = true; proc.emit('exit', 0); };
    calls.push({ cmd, args, proc });
    return proc;
  };
}

test('one pacat per stream, reopened when the format changes', () => {
  const calls = [];
  const out = new PipewireOut({ spawn: fakeSpawn(calls), log: { warn() {} } });
  const pcm = new Int16Array([1, 2, 3, 4]);
  out.write('1-4', { frequency: 48000, channel: 2 }, pcm);
  out.write('1-4', { frequency: 48000, channel: 2 }, pcm);
  out.write('2-5', { frequency: 16000, channel: 1 }, pcm);
  assert.equal(calls.length, 2);
  assert.equal(calls[0].cmd, 'pacat');
  assert.ok(calls[0].args.includes('--rate=48000') && calls[0].args.includes('--channels=2'));
  assert.ok(calls[1].args.includes('--rate=16000') && calls[1].args.includes('--channels=1'));
  out.write('1-4', { frequency: 44100, channel: 2 }, pcm);
  assert.equal(calls.length, 3, 'format change opens a new pacat');
  out.close();
});

test('idle streams are closed by sweep', () => {
  const calls = [];
  const out = new PipewireOut({ spawn: fakeSpawn(calls), idleMs: 100, log: { warn() {} } });
  out.write('1-4', { frequency: 48000, channel: 2 }, new Int16Array(4));
  assert.equal(out.streams.size, 1);
  out.sweep(Date.now() + 1000);
  assert.equal(out.streams.size, 0);
  out.close();
});
