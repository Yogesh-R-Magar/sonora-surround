/**
 * Minimal 100% offline QR Code SVG generator (Byte mode, ECC Level L, Versions 1-6).
 * Zero external CDN dependencies so Sonora Local works completely without internet.
 */
(function (global) {
  "use strict";

  const GF_EXP = new Uint8Array(512);
  const GF_LOG = new Uint8Array(256);
  (function initGF() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) GF_EXP[i] = GF_EXP[i - 255];
  })();

  function gfMul(a, b) {
    return a === 0 || b === 0 ? 0 : GF_EXP[GF_LOG[a] + GF_LOG[b]];
  }

  function rsGenerator(degree) {
    let poly = [1];
    for (let i = 0; i < degree; i++) {
      const next = new Array(poly.length + 1).fill(0);
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], GF_EXP[i]);
      }
      poly = next;
    }
    return poly;
  }

  function rsEncode(data, ecLen) {
    const gen = rsGenerator(ecLen);
    const out = new Uint8Array(data.length + ecLen);
    out.set(data);
    for (let i = 0; i < data.length; i++) {
      const coef = out[i];
      if (coef !== 0) {
        for (let j = 1; j < gen.length; j++) {
          out[i + j] ^= gfMul(gen[j], coef);
        }
      }
    }
    return out.slice(data.length);
  }

  // Version tables (Level L): [totalCodewords, ecCodewordsPerBlock, alignmentCenters]
  const VERSIONS = {
    1: [26, 7, []],
    2: [44, 10, [6, 18]],
    3: [70, 15, [6, 22]],
    4: [100, 20, [6, 26]],
    5: [134, 26, [6, 30]],
    6: [172, 36, [6, 34]],
  };

  function encodeQR(text) {
    const bytes = new TextEncoder().encode(text);
    let version = 1;
    for (let v = 1; v <= 6; v++) {
      const dataCap = VERSIONS[v][0] - VERSIONS[v][1];
      if (bytes.length + 3 <= dataCap) {
        version = v;
        break;
      }
      version = 6;
    }

    const [totalCW, ecCW, alignPos] = VERSIONS[version];
    const dataCW = totalCW - ecCW;
    const size = 17 + version * 4;

    // Build bit stream: Byte mode (0100), length (8 bits for V1-6), payload, terminator
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >> i) & 1);
    };
    pushBits(0b0100, 4);
    pushBits(bytes.length, 8);
    for (const b of bytes) pushBits(b, 8);
    pushBits(0, Math.min(4, dataCW * 8 - bits.length));
    while (bits.length % 8 !== 0) bits.push(0);

    const data = new Uint8Array(dataCW);
    let idx = 0;
    for (let i = 0; i < bits.length && idx < dataCW; i += 8) {
      let val = 0;
      for (let b = 0; b < 8; b++) val = (val << 1) | (bits[i + b] || 0);
      data[idx++] = val;
    }
    const pads = [0xec, 0x11];
    let p = 0;
    while (idx < dataCW) data[idx++] = pads[p++ & 1];

    const ec = rsEncode(data, ecCW);
    const codewords = new Uint8Array(totalCW);
    codewords.set(data, 0);
    codewords.set(ec, dataCW);

    // Matrix: -1 = empty, 0 = light, 1 = dark; isFunc tracks fixed patterns
    const mat = Array.from({ length: size }, () => new Int8Array(size).fill(-1));
    const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

    function setFunc(r, c, v) {
      if (r >= 0 && r < size && c >= 0 && c < size) {
        mat[r][c] = v ? 1 : 0;
        isFunc[r][c] = 1;
      }
    }

    function drawFinder(r0, c0) {
      for (let r = -1; r <= 7; r++) {
        for (let c = -1; c <= 7; c++) {
          const dark =
            r >= 0 && r <= 6 && c >= 0 && c <= 6 &&
            (r === 0 || r === 6 || c === 0 || c === 6 || (r >= 2 && r <= 4 && c >= 2 && c <= 4));
          setFunc(r0 + r, c0 + c, dark);
        }
      }
    }
    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Alignment patterns
    for (const r of alignPos) {
      for (const c of alignPos) {
        if (isFunc[r][c]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
            setFunc(r + dr, c + dc, dark);
          }
        }
      }
    }

    // Reserve format areas + dark module
    for (let i = 0; i < 9; i++) {
      if (i !== 6) {
        setFunc(8, i, false);
        setFunc(i, 8, false);
      }
    }
    for (let i = 0; i < 8; i++) {
      setFunc(8, size - 1 - i, false);
      setFunc(size - 1 - i, 8, false);
    }
    setFunc(size - 8, 8, true);

    // Place data bits in zig-zag columns, applying mask 0: (r + c) % 2 === 0
    let bitIdx = 0;
    const totalBits = codewords.length * 8;
    let upward = true;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let step = 0; step < size; step++) {
        const r = upward ? size - 1 - step : step;
        for (let j = 0; j < 2; j++) {
          const c = right - j;
          if (!isFunc[r][c]) {
            let bit = 0;
            if (bitIdx < totalBits) {
              bit = (codewords[bitIdx >> 3] >> (7 - (bitIdx & 7))) & 1;
              bitIdx++;
            }
            if ((r + c) % 2 === 0) bit ^= 1;
            mat[r][c] = bit;
          }
        }
      }
      upward = !upward;
    }

    // Format bits for ECC Level L (01) + Mask 0 (000) => precomputed BCH + mask = 0x77c4
    const fmt = 0x77c4;
    for (let i = 0; i <= 5; i++) setFunc(8, i, (fmt >> (14 - i)) & 1);
    setFunc(8, 7, (fmt >> 8) & 1);
    setFunc(8, 8, (fmt >> 7) & 1);
    setFunc(7, 8, (fmt >> 6) & 1);
    for (let i = 9; i < 15; i++) setFunc(14 - i, 8, (fmt >> (14 - i)) & 1);

    for (let i = 0; i < 8; i++) setFunc(8, size - 1 - i, (fmt >> i) & 1);
    for (let i = 0; i < 7; i++) setFunc(size - 7 + i, 8, (fmt >> (14 - i)) & 1);

    return mat;
  }

  function renderQrSvg(text) {
    const mat = encodeQR(text);
    const n = mat.length;
    const quiet = 2;
    const total = n + quiet * 2;
    let paths = "";
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (mat[r][c] === 1) {
          paths += `M${c + quiet},${r + quiet}h1v1h-1z`;
        }
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" shape-rendering="crispEdges"><rect width="${total}" height="${total}" fill="#ffffff"/><path d="${paths}" fill="#0c0d10"/></svg>`;
  }

  global.SonoraQR = { renderQrSvg };
})(window);
