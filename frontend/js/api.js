import { API_BASE_URL } from './config.js';

async function request(path, options = {}) {
  const url = `${API_BASE_URL}${path}`;
  const res = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    ...options,
  });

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
    request('/api/reservations', {
      method: 'POST',
      body: JSON.stringify(data),
    }),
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
