(() => {
  'use strict';

  function makeId(prefix = 'web') {
    if (window.crypto && typeof window.crypto.randomUUID === 'function') {
      return `${prefix}-${window.crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  }

  async function call(method, params = {}) {
    const res = await fetch('api/rpc', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json; charset=utf-8' },
      body: JSON.stringify({
        request_id: makeId('web'),
        method,
        params: params || {},
      }),
    });
    const text = await res.text();
    let payload;
    try {
      payload = JSON.parse(text);
    } catch (_) {
      const err = new Error(`HTTP ${res.status}: ${text.slice(0, 120)}`);
      err.httpStatus = res.status;
      throw err;
    }
    if (!payload.ok) {
      const msg = (payload.error && payload.error.message) || `RPC ${method} 失败`;
      const err = new Error(msg);
      err.code = payload.error && payload.error.code;
      err.httpStatus = res.status;
      throw err;
    }
    return payload.result;
  }

  function stableStringify(value) {
    if (value === null || typeof value !== 'object') return JSON.stringify(value);
    if (Array.isArray(value)) return `[${value.map(stableStringify).join(',')}]`;
    const keys = Object.keys(value)
      .filter((k) => value[k] !== undefined)
      .sort();
    return `{${keys.map((k) => `${JSON.stringify(k)}:${stableStringify(value[k])}`).join(',')}}`;
  }

  function isTerminalClientError(err) {
    if (!err) return false;
    const code = err.code;
    if (code) {
      return (
        code === 'invalid_request' ||
        code === 'unauthorized' ||
        code === 'not_found' ||
        code === 'conflict' ||
        code === 'invalid_config'
      );
    }
    const status = err.httpStatus;
    return typeof status === 'number' && status >= 400 && status < 500 && status !== 408 && status !== 429;
  }

  const MAX_IDEMPOTENCY_CACHE_SIZE = 64;
  const idempotencyCache = new Map();

  function stripIdempotencyKey(params) {
    if (!params || typeof params !== 'object' || Array.isArray(params)) {
      return params || {};
    }
    const clean = {};
    for (const k of Object.keys(params)) {
      if (k === 'idempotency_key' || params[k] === undefined) continue;
      clean[k] = params[k];
    }
    return clean;
  }

  function idempotencyCacheKey(method, params) {
    return `${String(method || '')}:${stableStringify(stripIdempotencyKey(params))}`;
  }

  function getOrCreateIdempotencyKey(cacheKey, prefix = 'op') {
    if (idempotencyCache.has(cacheKey)) {
      const existing = idempotencyCache.get(cacheKey);
      idempotencyCache.delete(cacheKey);
      idempotencyCache.set(cacheKey, existing);
      return existing;
    }
    while (idempotencyCache.size >= MAX_IDEMPOTENCY_CACHE_SIZE) {
      const oldestKey = idempotencyCache.keys().next().value;
      idempotencyCache.delete(oldestKey);
    }
    const key = makeId(prefix);
    idempotencyCache.set(cacheKey, key);
    return key;
  }

  async function callIdempotent(method, params = {}, prefix = 'op') {
    const cleanParams = stripIdempotencyKey(params);
    const cacheKey = idempotencyCacheKey(method, cleanParams);
    const idempotencyKey = getOrCreateIdempotencyKey(cacheKey, prefix);
    try {
      const result = await call(method, { ...cleanParams, idempotency_key: idempotencyKey });
      if (idempotencyCache.get(cacheKey) === idempotencyKey) {
        idempotencyCache.delete(cacheKey);
      }
      return result;
    } catch (err) {
      if (isTerminalClientError(err) && idempotencyCache.get(cacheKey) === idempotencyKey) {
        idempotencyCache.delete(cacheKey);
      }
      throw err;
    }
  }

  function idempotencyIntent(methodOrStore, intentIdOrPrefix, maybePrefix) {
    let method;
    let prefix;
    if (typeof methodOrStore === 'string') {
      method = methodOrStore;
      prefix = intentIdOrPrefix || 'op';
    } else {
      method = String(intentIdOrPrefix || '');
      prefix = maybePrefix || 'op';
    }
    let lastCacheKey = null;
    let lastKey = null;
    return {
      keyFor(paramsWithoutKey) {
        const cacheKey = idempotencyCacheKey(method, paramsWithoutKey);
        const key = getOrCreateIdempotencyKey(cacheKey, prefix);
        lastCacheKey = cacheKey;
        lastKey = key;
        return key;
      },
      onSuccess(paramsWithoutKey) {
        const cacheKey =
          paramsWithoutKey !== undefined ? idempotencyCacheKey(method, paramsWithoutKey) : lastCacheKey;
        if (cacheKey && (paramsWithoutKey !== undefined || idempotencyCache.get(cacheKey) === lastKey)) {
          idempotencyCache.delete(cacheKey);
        }
      },
      onError(err, paramsWithoutKey) {
        if (isTerminalClientError(err)) {
          const cacheKey =
            paramsWithoutKey !== undefined ? idempotencyCacheKey(method, paramsWithoutKey) : lastCacheKey;
          if (cacheKey && (paramsWithoutKey !== undefined || idempotencyCache.get(cacheKey) === lastKey)) {
            idempotencyCache.delete(cacheKey);
          }
        }
      },
    };
  }

  function subscribeLogs(onSignal, onStatus) {
    let es = null;
    let timer = null;
    let closed = false;
    let hadError = false;
    const scheduleReconnect = () => {
      if (closed || timer) return;
      timer = window.setTimeout(() => {
        timer = null;
        connect();
      }, 3000);
    };
    const connect = () => {
      if (closed) return;
      if (onStatus) onStatus('connecting');
      try {
        es = new EventSource('api/log-events');
        es.onopen = () => {
          const reconnected = hadError;
          hadError = false;
          if (onStatus) onStatus('live');
          if (reconnected && onSignal) onSignal();
        };
        es.addEventListener('logs', () => {
          if (onSignal) onSignal();
        });
        es.onerror = () => {
          hadError = true;
          if (onStatus) onStatus('reconnecting');
          if (!es || es.readyState === EventSource.CLOSED) {
            if (es) {
              es.close();
              es = null;
            }
            scheduleReconnect();
          }
        };
      } catch (_) {
        hadError = true;
        if (onStatus) onStatus('error');
        scheduleReconnect();
      }
    };
    connect();
    return () => {
      closed = true;
      if (timer) {
        window.clearTimeout(timer);
        timer = null;
      }
      if (es) {
        es.close();
        es = null;
      }
    };
  }

  window.PlannerRpc = {
    call,
    callIdempotent,
    subscribeLogs,
    makeId,
    stableStringify,
    isTerminalClientError,
    idempotencyIntent,
  };
})();
