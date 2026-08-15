#!/usr/bin/env node
/**
 * PWA 应用图标生成脚本（纯 Node 实现，无第三方依赖）
 * =========================================================
 * 生成 frontend/icons/icon-192.png 与 icon-512.png
 * 风格：深色科技主题（#0a0f1a 背景）+ 蓝色终端提示符图标（>_）
 *
 * 用法: node scripts/gen_pwa_icons.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

/* ────────────────────────── PNG 编码 ────────────────────────── */

// CRC32 表
const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
    t[n] = c >>> 0;
  }
  return t;
})();

function crc32(buf) {
  let c = 0xFFFFFFFF;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xFF] ^ (c >>> 8);
  return (c ^ 0xFFFFFFFF) >>> 0;
}

/** 构造一个 PNG chunk：长度 + 类型 + 数据 + CRC */
function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length, 0);
  const typeBuf = Buffer.from(type, 'ascii');
  const crcBuf = Buffer.alloc(4);
  crcBuf.writeUInt32BE(crc32(Buffer.concat([typeBuf, data])), 0);
  return Buffer.concat([len, typeBuf, data, crcBuf]);
}

/** 将 RGBA 像素矩阵编码为 PNG */
function encodePNG(width, height, rgba) {
  const sig = Buffer.from([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]);

  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;   // bit depth
  ihdr[9] = 6;   // color type: RGBA
  ihdr[10] = 0;  // compression
  ihdr[11] = 0;  // filter
  ihdr[12] = 0;  // interlace

  // 每行前加 filter 字节 0（None）
  const raw = Buffer.alloc((width * 4 + 1) * height);
  for (let y = 0; y < height; y++) {
    raw[y * (width * 4 + 1)] = 0;
    rgba.copy(raw, y * (width * 4 + 1) + 1, y * width * 4, (y + 1) * width * 4);
  }
  const idat = zlib.deflateSync(raw, { level: 9 });

  return Buffer.concat([
    sig,
    chunk('IHDR', ihdr),
    chunk('IDAT', idat),
    chunk('IEND', Buffer.alloc(0)),
  ]);
}

/* ────────────────────────── 绘制逻辑 ────────────────────────── */

/** 生成图标像素：深色背景 + 蓝色终端窗口 + >_ 提示符 */
function drawIcon(size) {
  const S = size;
  // 子采样抗锯齿（4x4）：缓冲区按子采样分辨率分配，避免溢出截断
  const SS = 4;
  const ssSize = size * SS;
  const px = Buffer.alloc(ssSize * ssSize * 4);

  // 颜色定义（与前端主题一致）
  const BG = [10, 15, 26, 255];        // #0a0f1a 深蓝黑背景
  const WIN = [59, 130, 246, 255];     // #3b82f6 蓝色终端窗口
  const WIN_DARK = [37, 99, 235, 255]; // 窗口渐变暗部
  const TITLE_BAR = [17, 24, 39, 255]; // #111827 标题栏
  const PROMPT = [255, 255, 255, 255]; // 白色 >_
  const CURSOR = [96, 165, 250, 255];  // 光标亮蓝

  /** 圆形距离场（圆角矩形）：返回到圆角矩形边缘的距离（>0 在外） */
  function roundedRectDist(x, y, cx, cy, w, h, r) {
    const dx = Math.max(Math.abs(x - cx) - (w / 2 - r), 0);
    const dy = Math.max(Math.abs(y - cy) - (h / 2 - r), 0);
    return Math.sqrt(dx * dx + dy * dy) - r;
  }

  /** 判断点是否在“>”形状内（简化的粗折线） */
  function insideChevron(x, y, cx, cy, scale) {
    // 参数化的折线路径
    const pts = [
      [-0.42, -0.5], [-0.12, 0], [-0.42, 0.5],   // 左臂
      [-0.06, 0.5], [0.42, 0], [-0.06, -0.5],     // 右臂（空心，取到线段距离）
    ];
    // 计算点到三条线段的最小距离
    function segDist(ax, ay, bx, by, px, py) {
      const abx = bx - ax, aby = by - ay;
      const t = Math.max(0, Math.min(1, ((px - ax) * abx + (py - ay) * aby) / (abx * abx + aby * aby)));
      const dx = px - (ax + t * abx), dy = py - (ay + t * aby);
      return Math.sqrt(dx * dx + dy * dy);
    }
    const segs = [
      [pts[0], pts[1]], [pts[1], pts[2]],  // 左臂两条
      [pts[3], pts[4]], [pts[4], pts[5]],  // 右臂两条
    ];
    // “>”的填充：左臂粗、右臂细
    let minD = Infinity;
    for (const [a, b] of segs) {
      const d = segDist(a[0] * scale + cx, a[1] * scale + cy, b[0] * scale + cx, b[1] * scale + cy, x, y);
      minD = Math.min(minD, d);
    }
    const armWidth = 0.16 * scale;
    return minD <= armWidth;
  }

  for (let sy = 0; sy < ssSize; sy++) {
    for (let sx = 0; sx < ssSize; sx++) {
      // 子采样坐标 -> 归一化 [-1, 1]（保持宽高比，图标为正方形）
      const nx = (sx / ssSize) * 2 - 1;
      const ny = (sy / ssSize) * 2 - 1;

      // 1) 背景：深色渐变（左上到右下轻微提亮）
      let r = BG[0] + (nx + 1) * 8;
      let g = BG[1] + (ny + 1) * 6;
      let b = BG[2] + 20;
      let a = 255;

      // 2) 终端窗口：居中圆角矩形（占 76%）
      const winW = 1.45, winH = 1.05, winR = 0.18;
      const winD = roundedRectDist(nx, ny, 0, 0, winW, winH, winR);
      if (winD <= 0) {
        // 窗口渐变填充
        const t = (ny + 1) / 2;
        r = WIN[0] * (1 - t) + WIN_DARK[0] * t;
        g = WIN[1] * (1 - t) + WIN_DARK[1] * t;
        b = WIN[2] * (1 - t) + WIN_DARK[2] * t;
        a = 255;

        // 3) 标题栏（窗口顶部 18%）
        if (ny < -0.55) {
          r = TITLE_BAR[0]; g = TITLE_BAR[1]; b = TITLE_BAR[2];
          // 标题栏三个小圆点
          for (const dx of [-0.28, -0.18, -0.08]) {
            if (Math.hypot(nx - dx, ny + 0.72) < 0.045) { r = 229; g = 83; b = 75; a = 255; }
          }
        }

        // 4) >_ 提示符（窗口内偏左）
        if (ny < 0.3 && ny > -0.45) {
          const scale = 0.34;
          if (insideChevron(nx + 0.05, ny, 0.08, 0, scale)) {
            r = PROMPT[0]; g = PROMPT[1]; b = PROMPT[2]; a = 255;
          }
          // 下划线 _（右侧）
          if (ny > -0.12 && ny < -0.06 && nx > 0.28 && nx < 0.52) {
            r = PROMPT[0]; g = PROMPT[1]; b = PROMPT[2]; a = 255;
          }
          // 光标方块（_ 右侧）
          if (ny > -0.12 && ny < 0.06 && nx > 0.56 && nx < 0.68) {
            r = CURSOR[0]; g = CURSOR[1]; b = CURSOR[2]; a = 255;
          }
        }
      }

      // 抗锯齿：边缘透明度（距离场）
      const edge = winD > 0 && winD < 0.03 ? (1 - winD / 0.03) : 1;
      a = Math.round(a * edge);

      // 写入子采样像素
      const idx = (sy * ssSize + sx) * 4;
      px[idx] = r; px[idx + 1] = g; px[idx + 2] = b; px[idx + 3] = a;
    }
  }

  // 子采样降采样到目标尺寸（4x4 平均）
  const out = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      let tr = 0, tg = 0, tb = 0, ta = 0;
      for (let dy = 0; dy < SS; dy++) {
        for (let dx = 0; dx < SS; dx++) {
          const idx = ((y * SS + dy) * ssSize + (x * SS + dx)) * 4;
          tr += px[idx]; tg += px[idx + 1]; tb += px[idx + 2]; ta += px[idx + 3];
        }
      }
      const n = SS * SS;
      const oi = (y * size + x) * 4;
      out[oi] = Math.round(tr / n);
      out[oi + 1] = Math.round(tg / n);
      out[oi + 2] = Math.round(tb / n);
      out[oi + 3] = Math.round(ta / n);
    }
  }
  return out;
}

/* ────────────────────────── 主流程 ────────────────────────── */

const OUT_DIR = path.join(__dirname, '..', 'frontend', 'icons');
fs.mkdirSync(OUT_DIR, { recursive: true });

for (const size of [192, 512]) {
  const rgba = drawIcon(size);
  const png = encodePNG(size, size, rgba);
  const file = path.join(OUT_DIR, `icon-${size}.png`);
  fs.writeFileSync(file, png);
  console.log(`✅ 已生成 ${file} (${png.length} bytes, ${size}x${size})`);
}
console.log('\n图标生成完成');
