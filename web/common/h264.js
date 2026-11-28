// maziX TeslaPI — minimal H.264 Annex-B helpers.
//
// Shared by the CarPlay page (browser) and mazix-carplay-bridge (Node 18+).
// No DOM or Node APIs: plain Uint8Array in, plain values out.

export const NAL = Object.freeze({ SLICE: 1, IDR: 5, SEI: 6, SPS: 7, PPS: 8, AUD: 9 });

/**
 * Locate NAL units in an Annex-B buffer (3- or 4-byte start codes).
 * Returns [{ type, start, end }] where start..end is the NAL (header byte
 * first, start code and trailing zero bytes excluded).
 */
export function nalUnits(u8) {
  const out = [];
  const n = u8.length;
  let start = -1;
  let i = 0;
  while (i + 2 < n) {
    if (u8[i] === 0 && u8[i + 1] === 0 && u8[i + 2] === 1) {
      if (start >= 0) pushNal(out, u8, start, i);
      start = i + 3;
      i += 3;
    } else if (u8[i + 2] > 1) {
      i += 3;           // no start code can begin in the next two bytes either
    } else {
      i += 1;
    }
  }
  if (start >= 0 && start < n) pushNal(out, u8, start, n);
  return out;
}

function pushNal(out, u8, start, end) {
  while (end > start && u8[end - 1] === 0) end -= 1;   // trailing_zero_8bits / 4-byte start code
  if (end > start) out.push({ type: u8[start] & 0x1f, start, end });
}

export function hasNalType(u8, type) {
  return nalUnits(u8).some((n) => n.type === type);
}

export function isKeyframe(u8) {
  return hasNalType(u8, NAL.IDR);
}

/** First NAL of `type` (without start code), or null. */
export function getNal(u8, type) {
  const n = nalUnits(u8).find((x) => x.type === type);
  return n ? u8.subarray(n.start, n.end) : null;
}

/** RFC 6381 codec string from an SPS NAL, e.g. "avc1.640028". */
export function avcCodecString(sps) {
  if (!sps || sps.length < 4) return null;
  const hex = (b) => b.toString(16).padStart(2, '0');
  return `avc1.${hex(sps[1])}${hex(sps[2])}${hex(sps[3])}`;
}

export function concatBytes(...parts) {
  const len = parts.reduce((a, p) => a + p.length, 0);
  const out = new Uint8Array(len);
  let o = 0;
  for (const p of parts) { out.set(p, o); o += p.length; }
  return out;
}

const START_CODE = new Uint8Array([0, 0, 0, 1]);

/** Prefix a bare NAL with a 4-byte start code. */
export function withStartCode(nal) {
  return concatBytes(START_CODE, nal);
}

/**
 * Split a raw Annex-B elementary stream (e.g. an .h264 file) into access
 * units. A new unit starts at an AUD, at SPS/PPS/SEI that follow a picture,
 * or at a slice whose first_mb_in_slice is 0 once the unit has a picture.
 * Used by the bridge's demo mode; the dongle already delivers whole units.
 */
export function splitAccessUnits(u8) {
  const nals = nalUnits(u8);
  const units = [];
  let cur = [];
  let hasPicture = false;
  const flush = () => {
    if (cur.length) units.push(concatBytes(...cur.map((n) => withStartCode(u8.subarray(n.start, n.end)))));
    cur = [];
    hasPicture = false;
  };
  for (const n of nals) {
    const vcl = n.type === NAL.SLICE || n.type === NAL.IDR;
    const firstMbZero = vcl && n.end > n.start + 1 && (u8[n.start + 1] & 0x80) !== 0;
    if (n.type === NAL.AUD && cur.length) flush();
    else if (hasPicture && (n.type === NAL.SPS || n.type === NAL.PPS || n.type === NAL.SEI)) flush();
    else if (hasPicture && vcl && firstMbZero) flush();
    cur.push(n);
    if (vcl) hasPicture = true;
  }
  flush();
  return units;
}
