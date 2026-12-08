/**
 * Standalone HTTP loopback server for Antigravity God Mode PM Company Director (v2.1.0).
 *
 * Designed for USB `adb reverse` / Android WebView and standalone desktop browser access.
 * Uses ONLY Node built-in modules (`node:http`, `node:crypto`, `node:fs`, `node:path`, `node:url`).
 * Enforces 6-digit PIN pairing (constant-time verify + 5-attempt / 300s lockout),
 * HttpOnly SameSite=Strict session cookie, and X-Director-Csrf header on mutations.
 */
import { createHash, randomBytes, randomInt, timingSafeEqual } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  applyDirectorDecision,
  buildDirectorSnapshot,
  setChatHold,
  toggleEntityGate,
} from './data_loader.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const SESSION_COOKIE_NAME = 'gm_director_sid';
const MAX_PIN_ATTEMPTS = 5;
const LOCKOUT_MS = 300 * 1000;
const SESSION_TTL_MS = 24 * 60 * 60 * 1000;
const MAX_BODY_BYTES = 128 * 1024;

function constantTimeStringEqual(a, b) {
  const ha = createHash('sha256').update(String(a ?? ''), 'utf8').digest();
  const hb = createHash('sha256').update(String(b ?? ''), 'utf8').digest();
  return timingSafeEqual(ha, hb);
}

function parseCookies(cookieHeader) {
  const out = {};
  const raw = String(cookieHeader || '');
  if (!raw) return out;
  for (const part of raw.split(';')) {
    const idx = part.indexOf('=');
    if (idx <= 0) continue;
    const key = part.slice(0, idx).trim();
    const val = part.slice(idx + 1).trim();
    if (key) out[key] = decodeURIComponent(val);
  }
  return out;
}

function sendJson(res, status, payload, extraHeaders = {}) {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    ...extraHeaders,
  });
  res.end(body);
}

function readJsonBody(req) {
  return new Promise((resolveBody, rejectBody) => {
    const chunks = [];
    let size = 0;
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        rejectBody(new Error('Payload too large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      const raw = Buffer.concat(chunks).toString('utf-8').trim();
      if (!raw) {
        resolveBody({});
        return;
      }
      try {
        const parsed = JSON.parse(raw);
        resolveBody(parsed && typeof parsed === 'object' ? parsed : {});
      } catch {
        rejectBody(new Error('Invalid JSON payload'));
      }
    });
    req.on('error', (err) => rejectBody(err));
  });
}

function parseCliArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i += 1) {
    const tok = argv[i];
    if (tok.startsWith('--')) {
      const k = tok.slice(2);
      const next = argv[i + 1];
      if (next !== undefined && !next.startsWith('--')) {
        args[k] = next;
        i += 1;
      } else {
        args[k] = 'true';
      }
    }
  }
  return args;
}

export function startStandaloneServer(options = {}) {
  const host = String(options.host || '127.0.0.1').trim() || '127.0.0.1';
  const requestedPort = options.port !== undefined ? Number(options.port) : 4517;
  const pin = String(options.pin || '').trim() || String(randomInt(100000, 1000000));
  const loaderOpts = {
    runtimeDir: options.runtimeDir,
    appDataDir: options.appDataDir,
    localConfigPath: options.localConfigPath,
    language: options.language,
    cacheTtlMs: options.cacheTtlMs !== undefined ? options.cacheTtlMs : 30000,
  };

  const sessions = new Map();
  let failedAttempts = 0;
  let lockoutUntil = 0;

  function getValidSession(req) {
    const cookies = parseCookies(req.headers.cookie);
    const sid = cookies[SESSION_COOKIE_NAME];
    if (!sid) return null;
    const sess = sessions.get(sid);
    if (!sess) return null;
    if (Date.now() > sess.expiresAt) {
      sessions.delete(sid);
      return null;
    }
    return { sid, ...sess };
  }

  function mergeParams(urlObj, bodyObj) {
    const out = {};
    for (const [k, v] of urlObj.searchParams.entries()) {
      out[k] = v;
    }
    if (bodyObj && typeof bodyObj === 'object') {
      Object.assign(out, bodyObj);
    }
    return out;
  }

  const server = createServer(async (req, res) => {
    try {
      const reqUrl = new URL(req.url || '/', `http://${host}`);
      const pathname = reqUrl.pathname;
      const method = (req.method || 'GET').toUpperCase();

      if ((method === 'GET' || method === 'HEAD') && pathname === '/api/health') {
        const body = JSON.stringify({ ok: true, mode: 'standalone', version: '2.1.0' });
        res.writeHead(200, {
          'Content-Type': 'application/json; charset=utf-8',
          'Content-Length': String(Buffer.byteLength(body)),
          'Cache-Control': 'no-store',
          'X-Content-Type-Options': 'nosniff',
        });
        res.end(method === 'HEAD' ? undefined : body);
        return;
      }

      if ((method === 'GET' || method === 'HEAD') && (pathname === '/' || pathname === '/index.html')) {
        const html = readFileSync(join(__dirname, 'index.html'), 'utf-8');
        res.writeHead(200, {
          'Content-Type': 'text/html; charset=utf-8',
          'Content-Length': String(Buffer.byteLength(html)),
          'X-Frame-Options': 'DENY',
          'X-Content-Type-Options': 'nosniff',
          'Cache-Control': 'no-store',
        });
        res.end(method === 'HEAD' ? undefined : html);
        return;
      }

      if (method === 'GET' && pathname === '/preload.js') {
        res.writeHead(200, {
          'Content-Type': 'application/javascript; charset=utf-8',
          'X-Content-Type-Options': 'nosniff',
          'Cache-Control': 'no-store',
        });
        res.end('window.__GOD_MODE_STANDALONE__ = true;\n');
        return;
      }

      if (method === 'GET' && pathname === '/api/auth/status') {
        const sess = getValidSession(req);
        if (!sess) {
          return sendJson(res, 200, { authenticated: false });
        }
        return sendJson(res, 200, { authenticated: true, csrfToken: sess.csrfToken });
      }

      if (method === 'POST' && pathname === '/api/auth/pin') {
        const now = Date.now();
        if (lockoutUntil > now) {
          const retryAfter = Math.max(1, Math.ceil((lockoutUntil - now) / 1000));
          return sendJson(
            res,
            429,
            { ok: false, error: 'Too many failed PIN attempts', retry_after: retryAfter },
            { 'Retry-After': String(retryAfter) },
          );
        }
        if (lockoutUntil > 0 && lockoutUntil <= now) {
          lockoutUntil = 0;
          failedAttempts = 0;
        }

        let body;
        try {
          body = await readJsonBody(req);
        } catch (err) {
          return sendJson(res, 400, { ok: false, error: err.message });
        }

        const candidate = String(body.pin || '').trim();
        if (!candidate || !constantTimeStringEqual(candidate, pin)) {
          failedAttempts += 1;
          if (failedAttempts >= MAX_PIN_ATTEMPTS) {
            lockoutUntil = Date.now() + LOCKOUT_MS;
            const retryAfter = Math.ceil(LOCKOUT_MS / 1000);
            return sendJson(
              res,
              429,
              { ok: false, error: 'Too many failed PIN attempts', retry_after: retryAfter },
              { 'Retry-After': String(retryAfter) },
            );
          }
          return sendJson(res, 401, {
            ok: false,
            error: 'Invalid PIN',
            attempts_remaining: Math.max(0, MAX_PIN_ATTEMPTS - failedAttempts),
          });
        }

        failedAttempts = 0;
        lockoutUntil = 0;
        const sid = randomBytes(24).toString('hex');
        const csrfToken = randomBytes(24).toString('hex');
        sessions.set(sid, {
          csrfToken,
          createdAt: Date.now(),
          expiresAt: Date.now() + SESSION_TTL_MS,
        });
        return sendJson(
          res,
          200,
          { ok: true, csrfToken },
          {
            'Set-Cookie': `${SESSION_COOKIE_NAME}=${encodeURIComponent(sid)}; HttpOnly; SameSite=Strict; Path=/`,
          },
        );
      }

      const isProtectedApi =
        pathname === '/api/director' ||
        pathname === '/api/gate' ||
        pathname === '/api/chat-hold' ||
        pathname === '/api/decision';

      if (!isProtectedApi) {
        return sendJson(res, 404, { ok: false, error: 'Not found' });
      }

      const sess = getValidSession(req);
      if (!sess) {
        return sendJson(res, 401, { ok: false, auth_required: true });
      }

      if (method === 'GET' && pathname === '/api/director') {
        const convId = String(reqUrl.searchParams.get('conversationId') || '').trim();
        const lang = String(reqUrl.searchParams.get('lang') || '').trim();
        const snap = buildDirectorSnapshot({
          ...loaderOpts,
          conversationId: convId,
          language: lang || loaderOpts.language,
        });
        return sendJson(res, 200, snap);
      }

      if (method === 'POST') {
        const csrfHeader = String(req.headers['x-director-csrf'] || '').trim();
        if (!csrfHeader || !constantTimeStringEqual(csrfHeader, sess.csrfToken)) {
          return sendJson(res, 403, { ok: false, error: 'Invalid CSRF token' });
        }

        let body;
        try {
          body = await readJsonBody(req);
        } catch (err) {
          return sendJson(res, 400, { ok: false, error: err.message });
        }
        const params = mergeParams(reqUrl, body);
        const conversationId = String(params.conversationId || '').trim();
        const lang = String(params.lang || '').trim();

        if (pathname === '/api/gate') {
          const entityId = String(params.entityId || '').trim();
          const gateKey = String(params.gateKey || '').trim();
          if (!entityId || !gateKey) {
            return sendJson(res, 400, { ok: false, error: 'Missing entityId or gateKey' });
          }
          const result = toggleEntityGate({ ...loaderOpts, entityId, gateKey });
          if (!result.ok) {
            return sendJson(res, 404, result);
          }
          const snapshot = buildDirectorSnapshot({
            ...loaderOpts,
            conversationId,
            language: lang || loaderOpts.language,
          });
          return sendJson(res, 200, { ...result, snapshot });
        }

        if (pathname === '/api/chat-hold') {
          const chatId = String(params.chatId || params.chat_id || '').trim();
          if (!chatId) {
            return sendJson(res, 400, { ok: false, error: 'Missing chatId' });
          }
          const rawPaused = params.paused;
          const paused =
            typeof rawPaused === 'boolean'
              ? rawPaused
              : String(rawPaused ?? 'true').trim().toLowerCase() !== 'false';
          const reason = typeof params.reason === 'string' ? params.reason.trim() : '';
          const result = setChatHold({ ...loaderOpts, chatId, paused, reason });
          if (!result.ok) {
            return sendJson(res, 404, result);
          }
          const snapshot = buildDirectorSnapshot({
            ...loaderOpts,
            conversationId,
            language: lang || loaderOpts.language,
          });
          return sendJson(res, 200, { ...result, snapshot });
        }

        if (pathname === '/api/decision') {
          const chatId = String(params.chatId || params.chat_id || '').trim();
          const entityId = String(params.entityId || params.entity_id || '').trim();
          const gateKey = String(params.gateKey || params.gate_key || '').trim();
          const kind = String(params.kind || '').trim();
          const modifiedFiles = params.modifiedFiles ?? params.modified_files;
          const decision = String(params.decision || '').trim().toLowerCase();
          const note = typeof params.note === 'string' ? params.note.trim() : '';
          const validTarget = Boolean(
            chatId || (entityId && gateKey) || (kind === 'customs_warn' && entityId),
          );
          if (!decision || !validTarget) {
            return sendJson(res, 400, { ok: false, error: 'Missing decision or target identifier' });
          }
          const result = applyDirectorDecision({
            ...loaderOpts,
            chatId,
            entityId,
            gateKey,
            kind,
            modifiedFiles,
            decision,
            note,
          });
          if (!result.ok) {
            const code = String(result.error || '').includes('Invalid decision') ? 400 : 404;
            return sendJson(res, code, result);
          }
          const snapshot = buildDirectorSnapshot({
            ...loaderOpts,
            conversationId,
            language: lang || loaderOpts.language,
          });
          return sendJson(res, 200, { ...result, snapshot });
        }
      }

      return sendJson(res, 405, { ok: false, error: 'Method not allowed' });
    } catch {
      if (!res.headersSent) {
        sendJson(res, 500, { ok: false, error: 'Internal server error' });
      } else if (!res.writableEnded) {
        res.end();
      }
    }
  });

  return new Promise((resolveStart, rejectStart) => {
    server.once('error', rejectStart);
    server.listen(requestedPort, host, () => {
      server.removeListener('error', rejectStart);
      const addr = server.address();
      const actualPort = addr && typeof addr === 'object' ? addr.port : requestedPort;
      const url = `http://${host}:${actualPort}`;
      if (options.logStartup !== false) {
        process.stdout.write(`DIRECTOR_PIN=${pin}\nDIRECTOR_URL=${url}\n`);
      }
      resolveStart({
        server,
        host,
        port: actualPort,
        pin,
        url,
        close: () =>
          new Promise((resClose) => {
            server.close(() => resClose());
          }),
      });
    });
  });
}

if (process.argv[1] && basename(process.argv[1]) === 'standalone_server.mjs') {
  const cli = parseCliArgs(process.argv.slice(2));
  const port = cli.port !== undefined ? Number(cli.port) : 4517;
  startStandaloneServer({
    host: cli.host || '127.0.0.1',
    port: Number.isFinite(port) ? port : 4517,
    pin: cli.pin || '',
    runtimeDir: cli['runtime-dir'],
    appDataDir: cli['appdata-dir'],
    localConfigPath: cli['local-config'],
    language: cli.lang,
  }).catch((err) => {
    process.stderr.write(`Standalone server failed: ${err && err.message ? err.message : err}\n`);
    process.exit(1);
  });
}
