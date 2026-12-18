/**
 * Caffora Frontend Configuration
 * Points to local Flask backend (port 5000) during local development
 * and points to the hosted Render backend API in production.
 */
const DEFAULT_LOCAL_API = 'http://127.0.0.1:5000';
const DEFAULT_PROD_API = 'https://caffora-api.onrender.com';

const IS_LOCAL_HOST =
  window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1';

export const API_BASE_URL = (
  window.CAFFORA_API_URL ||
  (IS_LOCAL_HOST ? DEFAULT_LOCAL_API : DEFAULT_PROD_API || window.location.origin)
).replace(/\/+$/, '');

export const CURRENCY_SYMBOL = '₹';

export function formatINR(amount) {
  const num = Number(amount || 0);
  const formatted = Number.isInteger(num)
    ? num.toLocaleString('en-IN')
    : num.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${CURRENCY_SYMBOL}${formatted}`;
}

export function resolveImageUrl(url) {
  const raw = String(url || '').trim();
  if (!raw) return '';
  if (raw.startsWith('http://') || raw.startsWith('https://') || raw.startsWith('data:')) {
    return raw;
  }
  if (raw.startsWith('/uploads/')) {
    return `${API_BASE_URL}${raw}`;
  }
  return raw;
}
