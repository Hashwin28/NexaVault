/**
 * API Client Module
 * 
 * Provides unified HTTP fetch client utilities with Bearer token injection,
 * JSON payload serialization, multipart FormData support, and resilient retry logic.
 */

export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api/v1';

let activeRefreshPromise = null;

async function refreshAccessToken() {
  if (activeRefreshPromise) {
    return activeRefreshPromise;
  }
  activeRefreshPromise = (async () => {
    try {
      const storedRefresh = typeof window !== 'undefined' ? sessionStorage.getItem('nexavault_refresh_token') : null;
      const res = await fetch(`${API_BASE_URL}/auth/refresh`, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: storedRefresh ? JSON.stringify({ refresh_token: storedRefresh }) : JSON.stringify({}),
      });
      if (!res.ok) {
        return null;
      }
      const data = await res.json();
      if (data?.access_token && typeof window !== 'undefined') {
        localStorage.setItem('nexavault_jwt_token', data.access_token);
        if (data.refresh_token) {
          sessionStorage.setItem('nexavault_refresh_token', data.refresh_token);
        }
        return data.access_token;
      }
      return null;
    } catch {
      return null;
    } finally {
      activeRefreshPromise = null;
    }
  })();
  return activeRefreshPromise;
}

// Global slow-request event helpers for UI status indicators
function notifySlowRequest(isSlow) {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('nexavault:server-status', { 
      detail: { isWaking: isSlow } 
    }));
  }
}

/**
 * Universal authenticated API fetch wrapper with:
 * - 2.5s slow request detection (cold start indicator)
 * - Safe idempotent GET retries with backoff on 502/503/504
 * - Non-crashing JSON parsing on proxy/gateway error responses
 * - Strict zero-mutation auto-retry safeguard
 */
export async function apiRequest(endpoint, options = {}, retries = 0) {
  const token = localStorage.getItem('nexavault_jwt_token');
  const method = (options.method || 'GET').toUpperCase();
  const isIdempotent = method === 'GET' || method === 'HEAD';

  const isFormData = typeof FormData !== 'undefined' && options.body instanceof FormData;

  const headers = {
    ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };

  const url = endpoint.startsWith('http') ? endpoint : `${API_BASE_URL}${endpoint}`;

  const config = {
    ...options,
    credentials: options.credentials || 'include',
    headers,
  };

  if (options.body && typeof options.body === 'object' && !isFormData) {
    config.body = JSON.stringify(options.body);
  } else if (isFormData) {
    config.body = options.body;
  }

  // Set up 2.5-second timer to detect server cold boot
  let isSlow = false;
  const slowTimer = setTimeout(() => {
    isSlow = true;
    notifySlowRequest(true);
  }, 2500);

  let response;
  try {
    response = await fetch(url, config);
  } catch (networkError) {
    clearTimeout(slowTimer);
    if (isSlow) notifySlowRequest(false);

    // Never retry intentionally cancelled / aborted requests
    if (networkError.name === 'AbortError' || config.signal?.aborted) {
      throw networkError;
    }

    // Auto-retry only safe GET requests on network failures (up to 2 times)
    if (isIdempotent && retries < 2) {
      await new Promise((res) => setTimeout(res, (retries + 1) * 1500));
      return apiRequest(endpoint, options, retries + 1);
    }
    throw new Error('Unable to connect to server. Please check your network or try again shortly.');
  } finally {
    clearTimeout(slowTimer);
    if (isSlow) notifySlowRequest(false);
  }

  // Handle server cold boot gateway timeouts (502/503/504) for GET requests
  if (!response.ok && [502, 503, 504].includes(response.status) && isIdempotent && retries < 2) {
    notifySlowRequest(true);
    await new Promise((res) => setTimeout(res, (retries + 1) * 2000));
    notifySlowRequest(false);
    return apiRequest(endpoint, options, retries + 1);
  }

  // Attempt single-flight refresh token rotation on 401 for protected endpoints
  const isAuthBypassEndpoint =
    endpoint.startsWith('/auth/login') ||
    endpoint.startsWith('/auth/register') ||
    endpoint.startsWith('/auth/refresh') ||
    endpoint.startsWith('/auth/logout');
  if (response.status === 401 && !options._isRetry && !isAuthBypassEndpoint) {
    const newAccessToken = await refreshAccessToken();
    if (newAccessToken) {
      const retryHeaders = {
        ...(options.headers || {}),
        Authorization: `Bearer ${newAccessToken}`,
      };
      return apiRequest(endpoint, { ...options, headers: retryHeaders, _isRetry: true }, retries);
    }
  }

  // Safe response parsing that will not crash if Render/Vercel returns an HTML error page
  let data = null;
  const contentType = response.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  } else {
    try {
      const text = await response.text();
      if (text.startsWith('{') && text.endsWith('}')) {
        data = JSON.parse(text);
      }
    } catch {
      data = null;
    }
  }

  if (!response.ok) {
    let errorMsg = 'An unexpected server error occurred.';
    if (data?.detail) {
      if (typeof data.detail === 'string') {
        errorMsg = data.detail;
      } else if (Array.isArray(data.detail)) {
        errorMsg = data.detail.map((d) => d.msg || JSON.stringify(d)).join(', ');
      } else {
        errorMsg = JSON.stringify(data.detail);
      }
    } else if (response.status === 502 || response.status === 503 || response.status === 504) {
      errorMsg = 'Vault server node is currently resuming from cold start. Please retry in a few seconds.';
    }

    const error = new Error(errorMsg);
    error.status = response.status;
    error.data = data;
    throw error;
  }

  return data;
}

/**
 * Resolves a media attachment path to an absolute URL,
 * using backend base URL if relative.
 */
export function getMediaUrl(path) {
  if (!path) return null;
  if (path.startsWith('http://') || path.startsWith('https://') || path.startsWith('data:')) {
    return path;
  }
  const base = API_BASE_URL.replace(/\/api\/v1\/?$/, '');
  const url = `${base}${path.startsWith('/') ? '' : '/'}${path}`;
  const token = typeof window !== 'undefined' ? localStorage.getItem('nexavault_jwt_token') : null;
  if (token) {
    const separator = url.includes('?') ? '&' : '?';
    return `${url}${separator}token=${encodeURIComponent(token)}`;
  }
  return url;
}

/**
 * Unwraps a paginated API envelope ({ items, ... }) into an array,
 * falling back cleanly if the payload is already an array.
 */
export function unwrapItems(res) {
  if (Array.isArray(res)) return res;
  if (res && Array.isArray(res.items)) return res.items;
  return [];
}

/**
 * Appends optional pagination params (limit, offset, cursor) to a URLSearchParams instance.
 */
export function appendPaginationParams(params, pagination = {}) {
  if (!pagination || typeof pagination !== 'object') return params;
  if (pagination.limit !== undefined && pagination.limit !== null) params.set('limit', String(pagination.limit));
  if (pagination.offset !== undefined && pagination.offset !== null) params.set('offset', String(pagination.offset));
  if (pagination.cursor) params.set('cursor', String(pagination.cursor));
  return params;
}
