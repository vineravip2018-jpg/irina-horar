import { spawnSync } from 'node:child_process';
import { copyFileSync, constants, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// Единый рендер карточек Ирины Владимировны.
// Использование: node render_final.mjs <browser.exe> <папка вывода> <batch.json>
// batch.json (UTF-8): [{ "id": "vk_101", "format": "wide|post|square", "title": "..." }]

const [browser, outputDirectory, batchPath] = process.argv.slice(2);
if (!browser || !outputDirectory || !batchPath) {
  throw new Error('Usage: node render_final.mjs <browser.exe> <output folder> <batch.json>');
}

const FORMATS = {
  wide:   { w: 1920, h: 1080, template: 'final_wide.html',   plate: 'plate_wide.png' },
  post:   { w: 1080, h: 1350, template: 'final_post.html',   plate: 'plate_vertical.png' },
  square: { w: 1080, h: 1080, template: 'final_square.html',  plate: 'plate_square.png' },
};

const here = dirname(fileURLToPath(import.meta.url));
const raw = readFileSync(batchPath, 'utf8').replace(/^\uFEFF/, '');
if (raw.includes('\uFFFD')) throw new Error('В задании битые символы (не UTF-8).');
const cards = JSON.parse(raw);
if (!Array.isArray(cards) || !cards.length) throw new Error('Ожидается непустой массив карточек.');

const plates = {};
for (const [format, meta] of Object.entries(FORMATS)) {
  plates[format] = 'data:image/png;base64,' +
    readFileSync(join(here, 'assets', meta.plate)).toString('base64');
}
const templates = {};
for (const [format, meta] of Object.entries(FORMATS)) {
  const t = readFileSync(join(here, meta.template), 'utf8');
  if (!t.includes('charset="utf-8"')) throw new Error(`В шаблоне ${meta.template} нет UTF-8.`);
  templates[format] = t.replace(/src="assets\/plate_[a-z]+\.png"/, `src="${plates[format]}"`);
}

const output = resolve(outputDirectory);
mkdirSync(output, { recursive: true });
const work = mkdtempSync(join(tmpdir(), 'irina-final-'));
const seen = new Set();
let step = 0;
const flags = (w, h) => ['--headless=new', '--disable-gpu', '--hide-scrollbars',
  '--disable-background-networking', '--force-device-scale-factor=1',
  `--window-size=${w},${h}`, '--virtual-time-budget=4000',
  `--user-data-dir=${join(work, 'profile-' + (step++))}`];

try {
  for (const card of cards) {
    const format = FORMATS[card.format] ? card.format : 'wide';
    const { w, h } = FORMATS[format];

    const id = String(card.id || '').trim();
    if (!/^[a-z0-9_]{1,64}$/i.test(id) || seen.has(format + '/' + id)) throw new Error(`Нужен уникальный id: ${id}`);
    seen.add(format + '/' + id);

    const title = String(card.title || '').trim();
    if (!title) throw new Error(`Пустой заголовок: ${id}`);
    if (title.includes('\uFFFD') || /\?\?\?/.test(title)) throw new Error(`Потеря кодировки: ${id}`);

    const html = templates[format]
      .replace('</head>', `<script>window.CARD=${JSON.stringify({ format, title }).replaceAll('<', '\\u003c')};</script></head>`);
    const page = join(work, `${id}.html`);
    writeFileSync(page, html, 'utf8');

    const dom = spawnSync(browser, [...flags(w, h), '--dump-dom', pathToFileURL(page).href],
      { windowsHide: true, encoding: 'utf8', timeout: 45000 });
    const text = dom.stdout || '';
    if (!text.includes(`data-size="`)) throw new Error(`Рендер не завершился: ${id}`);
    const lines = parseInt((text.match(/data-lines="(\d+)"/) || [])[1] || '9');
    if (lines > 3) throw new Error(`Заголовок не влез в три строки (${lines}): ${id}`);
    const probe = title.slice(0, 12);
    if (probe && !text.includes(probe)) throw new Error(`Кириллица повреждена: ${id}`);

    const shot = join(work, `${id}.png`);
    const rendered = spawnSync(browser, [...flags(w, h), `--screenshot=${shot}`, pathToFileURL(page).href],
      { windowsHide: true, timeout: 60000 });
    if (!existsSync(shot)) throw new Error(`Нет файла: ${id}`);
    const png = readFileSync(shot);
    if (png.readUInt32BE(16) !== w || png.readUInt32BE(20) !== h) {
      throw new Error(`Размер ${id}: ${png.readUInt32BE(16)}x${png.readUInt32BE(20)} вместо ${w}x${h}`);
    }

    const destination = join(output, `${format}_${id}.png`);
    copyFileSync(shot, destination);
    console.log(`${destination}  ${w}x${h}  кегль ${lines <= 3 ? '' : '?'}${(text.match(/data-size="(\d+)"/) || [])[1] || '?'}px  строк ${lines}`);
  }
} finally {
  rmSync(work, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
}
