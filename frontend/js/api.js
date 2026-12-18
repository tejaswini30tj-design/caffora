import { API_BASE_URL } from './config.js';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function request(path, options = {}, retries = 2) {
  const url = `${API_BASE_URL}${path}`;
  let res;
  try {
    res = await fetch(url, {
      headers: {
        'Content-Type': 'application/json',
        ...(options.headers || {}),
      },
      ...options,
    });
  } catch (err) {
    if (retries > 0 && (!options.method || options.method === 'GET')) {
      await sleep(1800);
      return request(path, options, retries - 1);
    }
    throw err;
  }

  if ([502, 503, 504].includes(res.status) && retries > 0) {
    await sleep(1800);
    return request(path, options, retries - 1);
  }

  const payload = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(payload.error || `Request failed (${res.status})`);
  }
  return payload;
}

export const api = {
  health: () => request('/api/health'),
  getMenu: () => request('/api/menu'),
  createReservation: (data) =>
    request(
      '/api/reservations',
      {
        method: 'POST',
        body: JSON.stringify(data),
      },
      1
    ),
  getReservationStatus: ({ token = '', view = '' }) => {
    const params = new URLSearchParams();
    if (token) params.set('token', token);
    else if (view) params.set('view', view);
    return request(`/api/reservations/status?${params.toString()}`);
  },
  lookupReservation: (reservationCode, guestEmail) =>
    request('/api/reservations/lookup', {
      method: 'POST',
      body: JSON.stringify({
        reservation_code: reservationCode,
        guest_email: guestEmail,
      }),
    }),
  getVapidPublicKey: () => request('/api/push/vapid-public-key'),
  subscribePush: ({ trackingToken = '', viewToken = '', subscription }) =>
    request('/api/push/subscribe', {
      method: 'POST',
      body: JSON.stringify({
        tracking_token: trackingToken,
        view_token: viewToken,
        subscription,
      }),
    }),
};
