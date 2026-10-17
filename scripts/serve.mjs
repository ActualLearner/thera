#!/usr/bin/env node
/**
 * Tiny static file server for previewing the HUD in a browser (demo mode):
 *
 *   npm run serve            → http://localhost:5173?demo=1
 *
 * The Tauri webview does NOT use this in production; `frontendDist` serves
 * ../src/hud directly. This exists so `package.json` has no mysterious entry
 * and offline review can open the HUD without a host server.
 */
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('../src/hud', import.meta.url));
const PORT = Number(process.env.PORT ?? 5179);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url ?? '/', 'http://localhost');
    let path = decodeURIComponent(url.pathname);
    if (path === '/') path = '/index.html';
    const file = normalize(join(ROOT, path));
    if (!file.startsWith(ROOT)) {
      res.writeHead(403).end('forbidden');
      return;
    }
    const body = await readFile(file);
    res.writeHead(200, { 'content-type': MIME[extname(file)] ?? 'application/octet-stream' });
    res.end(body);
  } catch {
    res.writeHead(404).end('not found');
  }
});

server.listen(PORT, () => console.log(`HUD preview → http://localhost:${PORT}/?demo=1`));
