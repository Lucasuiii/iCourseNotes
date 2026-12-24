import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..');
const readerRoot = path.resolve(repoRoot, 'frontend/reader');

const MIME: Record<string, string> = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
};

function sharedReaderPlugin(): Plugin {
  return {
    name: 'ics-shared-reader',
    configureServer(server) {
      server.middlewares.use('/reader', (req, res, next) => {
        const cleanPath = (req.url || '/').split('?')[0];
        const rel = cleanPath === '/' ? 'reader.html' : cleanPath.replace(/^\/+/, '');
        const full = path.resolve(readerRoot, rel);
        if (!full.startsWith(readerRoot + path.sep) || !fs.existsSync(full) || !fs.statSync(full).isFile()) {
          next();
          return;
        }
        const ext = path.extname(full).toLowerCase();
        res.setHeader('Content-Type', MIME[ext] || 'application/octet-stream');
        fs.createReadStream(full).pipe(res);
      });
    },
    closeBundle() {
      // Copy shared reader assets into dist/reader for standalone static preview.
      // Tauri bundles ../../frontend/reader directly via tauri.conf.json resources.
      const outReader = path.resolve(__dirname, 'dist/reader');
      if (fs.existsSync(readerRoot)) {
        fs.cpSync(readerRoot, outReader, { recursive: true, force: true });
      }
    },
  };
}

function devRpcPlugin(): Plugin {
  let child: ChildProcessWithoutNullStreams | null = null;
  let nextId = 1;
  const pending = new Map<number, (line: string) => void>();

  function ensureChild(): ChildProcessWithoutNullStreams {
    if (child && !child.killed) return child;
    const py = process.env.ICOURSE_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
    const args = ['-m', 'windows_app.rpc'];
    if (process.env.ICOURSE_WORKSPACE) {
      args.push('--workspace', process.env.ICOURSE_WORKSPACE);
    }
    const proc = spawn(py, args, { cwd: repoRoot, stdio: ['pipe', 'pipe', 'inherit'] });
    const rl = readline.createInterface({ input: proc.stdout });
    rl.on('line', (line) => {
      try {
        const parsed = JSON.parse(line);
        const resolver = pending.get(parsed.id);
        if (resolver) {
          pending.delete(parsed.id);
          resolver(line);
        }
      } catch {
        // Ignore malformed lines in dev bridge.
      }
    });
    proc.on('exit', () => {
      child = null;
      for (const [, resolve] of pending) {
        resolve(JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: -32000, message: 'RPC process exited' } }));
      }
      pending.clear();
    });
    child = proc;
    return proc;
  }

  return {
    name: 'ics-dev-rpc',
    configureServer(server) {
      server.httpServer?.once('close', () => {
        if (child) {
          child.kill();
          child = null;
        }
      });
      server.middlewares.use('/__rpc', (req, res) => {
        if (process.env.ICOURSE_DEV_RPC !== '1') {
          res.statusCode = 503;
          res.setHeader('Content-Type', 'application/json');
          res.end(JSON.stringify({ error: { code: -32000, message: 'ICOURSE_DEV_RPC not enabled' } }));
          return;
        }
        if (req.method !== 'POST') {
          res.statusCode = 405;
          res.end();
          return;
        }
        const chunks: Buffer[] = [];
        req.on('data', (c: Buffer) => chunks.push(c));
        req.on('end', () => {
          try {
            const body = JSON.parse(Buffer.concat(chunks).toString('utf-8'));
            const id = nextId++;
            const payload = JSON.stringify({ jsonrpc: '2.0', id, method: body.method, params: body.params ?? {} });
            const proc = ensureChild();
            const timer = setTimeout(() => {
              pending.delete(id);
              res.statusCode = 504;
              res.setHeader('Content-Type', 'application/json');
              res.end(JSON.stringify({ error: { code: -32000, message: 'RPC timeout' } }));
            }, 60_000);
            pending.set(id, (line) => {
              clearTimeout(timer);
              res.setHeader('Content-Type', 'application/json; charset=utf-8');
              res.end(line);
            });
            proc.stdin.write(payload + '\n');
          } catch (err) {
            res.statusCode = 400;
            res.setHeader('Content-Type', 'application/json');
            res.end(JSON.stringify({ error: { code: -32700, message: String(err) } }));
          }
        });
      });
    },
    closeBundle() {
      if (child) {
        child.kill();
        child = null;
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), sharedReaderPlugin(), devRpcPlugin()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
  },
  test: {
    environment: 'jsdom',
    globals: true,
  },
});
