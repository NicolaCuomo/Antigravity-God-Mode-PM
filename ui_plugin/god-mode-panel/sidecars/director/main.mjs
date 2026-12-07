/**
 * Native Company Director sidecar backend for Antigravity God Mode PM v2.0.0.
 *
 * Serves the Right Side-Panel UI (/ -> index.html), live director snapshot
 * (GET /api/director), and atomic human-approval gate toggle (POST /api/gate).
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { SidecarApp, Response } from 'sidecar_sdk';
import { buildDirectorSnapshot, toggleEntityGate } from './data_loader.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));

function extractRequestParams(data, extra) {
  const out = {};
  if (typeof data === 'string') {
    try {
      Object.assign(out, JSON.parse(data));
    } catch {
      // Ignore unparseable string payload.
    }
  } else if (Buffer.isBuffer(data)) {
    try {
      Object.assign(out, JSON.parse(data.toString('utf-8')));
    } catch {
      // Ignore unparseable buffer payload.
    }
  } else if (data && typeof data === 'object') {
    if (data.query && typeof data.query === 'object') Object.assign(out, data.query);
    if (data.body && typeof data.body === 'object') Object.assign(out, data.body);
    else if (typeof data.body === 'string') {
      try {
        Object.assign(out, JSON.parse(data.body));
      } catch {
        // Ignore unparseable body string.
      }
    }
    Object.assign(out, data);
  }
  if (extra && typeof extra === 'object') {
    if (extra.query && typeof extra.query === 'object') {
      for (const [k, v] of Object.entries(extra.query)) {
        if (out[k] === undefined) out[k] = v;
      }
    }
    if (typeof extra.url === 'string') {
      try {
        const u = new URL(extra.url, 'http://127.0.0.1');
        for (const [k, v] of u.searchParams.entries()) {
          if (out[k] === undefined) out[k] = v;
        }
      } catch {
        // Ignore malformed relative URL.
      }
    }
  }
  return out;
}

const app = new SidecarApp();

app.page('/', () => readFileSync(join(__dirname, 'index.html'), 'utf-8'));

app.api(
  '/api/director',
  (data) => {
    const params = extractRequestParams(data);
    const conversationId =
      (typeof params.conversationId === 'string' && params.conversationId.trim()) ||
      app.config?.conversationId ||
      '';
    const lang = typeof params.lang === 'string' ? params.lang.trim() : '';
    return buildDirectorSnapshot({
      conversationId,
      language: lang || undefined,
    });
  },
  'GET',
);

app.api(
  '/api/gate',
  (data, req) => {
    const params = extractRequestParams(data, req);
    const entityId = typeof params.entityId === 'string' ? params.entityId.trim() : '';
    const gateKey = typeof params.gateKey === 'string' ? params.gateKey.trim() : '';
    const lang = typeof params.lang === 'string' ? params.lang.trim() : '';

    if (!entityId || !gateKey) {
      return new Response(JSON.stringify({ ok: false, error: 'Missing entityId or gateKey' }), {
        status: 400,
        contentType: 'application/json',
      });
    }

    const result = toggleEntityGate({ entityId, gateKey });
    if (!result.ok) {
      return new Response(JSON.stringify(result), {
        status: 404,
        contentType: 'application/json',
      });
    }

    const conversationId =
      (typeof params.conversationId === 'string' && params.conversationId.trim()) ||
      app.config?.conversationId ||
      '';
    const snapshot = buildDirectorSnapshot({
      conversationId,
      language: lang || undefined,
    });
    return { ...result, snapshot };
  },
  'POST',
);

app.run();
