const MAX_RETRIES = 3;
const INITIAL_BACKOFF_MS = 200;

const HOP_BY_HOP_HEADERS = [
  'connection',
  'keep-alive',
  'proxy-authorization',
  'proxy-authenticate',
  'te',
  'trailer',
  'trailers',
  'transfer-encoding',
  'upgrade',
];

export default {
  async fetch(request, env, ctx) {
    const requestUrl = new URL(request.url);
    const upstreamBase = configuredOrigin(env.SKYGRID_UPSTREAM, requestUrl);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders() });
    }

    if (!upstreamBase) {
      return Response.json({
        status: 'unavailable',
        service: 'SkyGrid Cloudflare Edge',
        upstreamConfigured: false,
      }, { status: 503, headers: securityHeaders() });
    }

    if (requestUrl.pathname === '/health') {
      return Response.json({
        status: 'ok',
        service: 'SkyGrid Cloudflare Edge',
        upstreamConfigured: true,
        upstreamHealth: 'unverified',
        timestamp: new Date().toISOString(),
      }, {
        headers: securityHeaders(),
      });
    }

    // Do not replay submissions when an upstream connection fails.
    const attempts = ['GET', 'HEAD'].includes(request.method) ? MAX_RETRIES : 1;
    for (let attempt = 1; attempt <= attempts; attempt++) {
      if (attempt > 1) {
        await sleep(INITIAL_BACKOFF_MS * 2 ** (attempt - 2));
      }

      try {
        const upstreamResponse = await fetch(buildUpstreamUrl(requestUrl, upstreamBase), {
          method: request.method,
          headers: upstreamRequestHeaders(request, upstreamBase),
          body: request.body,
          redirect: 'manual',
        });

        if (upstreamResponse.status >= 500 && upstreamResponse.status < 600 && attempt < attempts) {
          await upstreamResponse.body?.cancel();
          continue;
        }

        const headers = responseHeaders(upstreamResponse, request);
        logCookieMetadata(upstreamResponse, env, ctx);

        return new Response(upstreamResponse.body, {
          status: upstreamResponse.status,
          statusText: upstreamResponse.statusText,
          headers,
        });
      } catch {
        // The public error response must not include origin details.
      }
    }

    return Response.json({
      status: 'degraded',
      service: 'SkyGrid Cloudflare Edge',
      message: 'Upstream unavailable',
      timestamp: new Date().toISOString(),
    }, {
      status: 502,
      headers: securityHeaders(),
    });
  },
};

function configuredOrigin(value, requestUrl) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password ||
        url.search || url.hash || url.pathname !== '/' ||
        url.hostname === requestUrl.hostname) return null;
    return url.origin;
  } catch {
    return null;
  }
}

function buildUpstreamUrl(requestUrl, upstreamBase) {
  const upstream = new URL(upstreamBase);
  const out = new URL(requestUrl.toString());
  out.protocol = upstream.protocol;
  out.hostname = upstream.hostname;
  out.port = upstream.port;
  return out.toString();
}

function upstreamRequestHeaders(request, upstreamBase) {
  const upstream = new URL(upstreamBase);
  const headers = new Headers(request.headers);

  for (const header of HOP_BY_HOP_HEADERS) headers.delete(header);

  headers.set('host', upstream.host);
  headers.set('x-skygrid-edge', 'cloudflare-worker');
  headers.set('x-forwarded-host', new URL(request.url).host);

  return headers;
}

function responseHeaders(response, request) {
  const headers = new Headers(response.headers);

  for (const header of HOP_BY_HOP_HEADERS) headers.delete(header);

  headers.set('x-skygrid-edge', 'cloudflare-worker');
  headers.set('x-content-type-options', 'nosniff');
  headers.set('referrer-policy', 'strict-origin-when-cross-origin');

  if (!['GET', 'HEAD'].includes(request.method) || request.headers.has('authorization') ||
      request.headers.has('cookie') || headers.has('set-cookie')) {
    headers.set('cache-control', 'private, no-store');
  } else if (!headers.has('cache-control')) {
    const contentType = headers.get('content-type') || '';
    const cacheValue = contentType.includes('text/html')
      ? 'public, max-age=30'
      : 'public, max-age=60';
    headers.set('cache-control', cacheValue);
  }

  for (const [key, value] of corsHeaders()) headers.set(key, value);

  return headers;
}

function corsHeaders() {
  return new Headers({
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'GET,HEAD,POST,PUT,PATCH,DELETE,OPTIONS',
    'access-control-allow-headers': 'Content-Type, Authorization, X-Requested-With',
    'access-control-expose-headers': 'x-skygrid-edge',
  });
}

function securityHeaders() {
  const headers = corsHeaders();
  headers.set('x-skygrid-edge', 'cloudflare-worker');
  headers.set('cache-control', 'no-store');
  headers.set('x-content-type-options', 'nosniff');
  return headers;
}

function logCookieMetadata(response, env, ctx) {
  if (!env.COOKIE_LOGGER || !ctx?.waitUntil) return;

  const getAll = typeof response.headers.getAll === 'function'
    ? response.headers.getAll.bind(response.headers)
    : null;
  const setCookies = getAll ? getAll('Set-Cookie') : [];

  if (!setCookies.length) return;

  const id = env.COOKIE_LOGGER.idFromName('global');
  const object = env.COOKIE_LOGGER.get(id);
  const entries = setCookies.map(parseSetCookie).map((entry) => ({
    ...entry,
    timestamp: new Date().toISOString(),
  }));

  ctx.waitUntil(object.fetch('https://cookie-logger.internal/append', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ entries }),
  }).catch((error) => console.error('Cookie metadata log failed', error.message)));
}

function parseSetCookie(setCookie) {
  const parts = setCookie.split(';').map((part) => part.trim()).filter(Boolean);
  const [nameValue, ...attrs] = parts;
  const eq = nameValue.indexOf('=');
  const name = eq >= 0 ? nameValue.slice(0, eq).trim() : nameValue;
  const out = { name };

  for (const attr of attrs) {
    const [rawKey, ...rest] = attr.split('=');
    const key = rawKey.toLowerCase();
    const value = rest.join('=').trim();

    if (key === 'path') out.path = value;
    else if (key === 'domain') out.domain = value;
    else if (key === 'max-age') out.maxAge = Number(value);
    else if (key === 'httponly') out.httpOnly = true;
    else if (key === 'secure') out.secure = true;
    else if (key === 'samesite') out.sameSite = value;
  }

  return out;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
