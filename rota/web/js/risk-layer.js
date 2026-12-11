// Draws the risk layers (areas, affected roads, risky buildings) on the map.
import { SCALE } from "./util.js";

export function parseRisk(buffer) {
  const data = new Int32Array(buffer);
  let at = 0;
  const rects = [], lines = [], points = [];
  for (let n = data[at++]; n > 0; n--, at += 4) {
    rects.push([data[at] / SCALE, data[at + 1] / SCALE, data[at + 2] / SCALE, data[at + 3] / SCALE]);
  }
  for (let n = data[at++]; n > 0; n--) {
    const count = data[at++], line = [];
    for (let i = 0; i < count; i++, at += 2) line.push([data[at] / SCALE, data[at + 1] / SCALE]);
    lines.push(line);
  }
  for (let n = data[at++]; n > 0; n--, at += 2) points.push([data[at] / SCALE, data[at + 1] / SCALE]);
  return { buffer, rects, lines, points };
}

const LAYERS = ["flood", "fire", "quake"];

export function drawRisk(ctx, map) {
  for (const layer of LAYERS) {
    const data = map.risk[layer];
    if (!data) continue;
    const colour = map.css(`--risk-${layer}`);
    ctx.save();
    ctx.fillStyle = colour;
    ctx.globalAlpha = 0.22;
    for (const [x0, y0, x1, y1] of data.rects) {
      const [ax, ay] = map.screen([x0, y0]), [bx, by] = map.screen([x1, y1]);
      if (bx < 0 || by < 0 || ax > map.width || ay > map.height) continue;
      ctx.fillRect(ax, ay, Math.max(1, bx - ax), Math.max(1, by - ay));
    }
    ctx.globalAlpha = 0.9;
    ctx.strokeStyle = colour;
    ctx.lineWidth = 4.5;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    for (const line of data.lines) {
      ctx.beginPath();
      line.forEach((w, i) => {
        const [x, y] = map.screen(w);
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      });
      ctx.stroke();
    }
    ctx.fillStyle = colour;
    for (const w of data.points) {
      const [x, y] = map.screen(w);
      if (x < -8 || y < -8 || x > map.width + 8 || y > map.height + 8) continue;
      ctx.beginPath();
      ctx.moveTo(x, y - 5); ctx.lineTo(x + 5, y); ctx.lineTo(x, y + 5); ctx.lineTo(x - 5, y);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
  }
}
