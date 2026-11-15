// Renderiza un HTML animado de LUMIERE-VIDEO a .webm con Playwright.
// Uso: node render.mjs <html-path> <salida.webm> [duracion_seg]
// El video se graba a 1080x1920 (viewport fijo del HTML).

import { chromium } from 'playwright';
import { mkdirSync, renameSync, readdirSync, statSync } from 'node:fs';
import { resolve, dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';

const [,, htmlPath, outPath, durArg] = process.argv;
if (!htmlPath || !outPath) {
  console.error('Uso: node render.mjs <html-path> <salida.webm> [duracion_seg]');
  process.exit(1);
}

const htmlAbs = resolve(htmlPath);
const outAbs = resolve(outPath);
mkdirSync(dirname(outAbs), { recursive: true });

// Duración por defecto: leer data-duration del HTML o 30s
let duration = parseFloat(durArg) || 30;
try {
  const { readFileSync } = await import('node:fs');
  const html = readFileSync(htmlAbs, 'utf8');
  const m = html.match(/data-duration="([\d.]+)"/);
  if (m) duration = parseFloat(m[1]);
} catch { /* fallback */ }

const tmpDir = join(dirname(outAbs), `.pw-${Date.now()}`);
mkdirSync(tmpDir, { recursive: true });

const browser = await chromium.launch();
const context = await browser.newContext({
  viewport: { width: 1080, height: 1920 },
  recordVideo: { dir: tmpDir, size: { width: 1080, height: 1920 } },
});
const page = await context.newPage();
await page.goto(pathToFileURL(htmlAbs).href);
await page.waitForTimeout(duration * 1000 + 800); // margen de salida
await context.close();
await browser.close();

// Playwright guarda el webm con nombre aleatorio dentro del dir
const files = readdirSync(tmpDir).filter(f => f.endsWith('.webm'));
if (!files.length) {
  console.error('Playwright no generó video');
  process.exit(1);
}
const webm = join(tmpDir, files[0]);
renameSync(webm, outAbs);
console.log(`OK ${outAbs} (${(statSync(outAbs).size / 1024).toFixed(0)} KB, ~${duration}s)`);
