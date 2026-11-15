// Renderiza un HTML animado de LUMIERE-VIDEO a .webm con Playwright.
// Uso: node render.mjs <html-path> <salida.webm> [duracion_seg]
// El video se graba a 1080x1920 (viewport fijo del HTML).

import { mkdirSync, renameSync, readdirSync, statSync } from 'node:fs';
import { resolve, dirname, join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { fileURLToPath } from 'node:url';

// Los browsers viven en ./.browsers del proyecto (la cache global
// del sistema la borran limpiadores de ~/.cache).
process.env.PLAYWRIGHT_BROWSERS_PATH =
  join(dirname(fileURLToPath(import.meta.url)), '.browsers');

const { chromium } = await import('playwright');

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

// Convertir a MP4 si hay ffmpeg estático en ~/bin (mejor compatibilidad)
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
const ffmpeg = join(homedir(), 'bin', 'ffmpeg');
if (existsSync(ffmpeg)) {
  const mp4 = outAbs.replace(/\.webm$/i, '.mp4');
  try {
    execFileSync(ffmpeg, ['-y', '-i', outAbs, '-c:v', 'libx264',
      '-pix_fmt', 'yuv420p', '-movflags', '+faststart', mp4],
      { stdio: 'pipe' });
    console.log(`MP4 ${mp4} (${(statSync(mp4).size / 1024).toFixed(0)} KB)`);
  } catch (e) {
    console.error('Conversión MP4 falló (webm sigue válido):', e.message);
  }
}
