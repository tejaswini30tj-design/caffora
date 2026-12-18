/**
 * Caffora Kitchen & Roastery (Indiranagar, Bengaluru) Main Entrypoint
 */

import { api } from './api.js';
import { API_BASE_URL } from './config.js';
import { initExplodeHero } from './explodeHero.js';
import { createMenuBook } from './menuBook.js';

function createToast() {
  const el = document.getElementById('toast-banner');
  let timer = null;
  return (msg, tone = 'info') => {
    el.textContent = msg;
    el.className = `toast-banner visible${tone === 'ok' ? ' tone-ok' : tone === 'err' ? ' tone-err' : ''}`;
    clearTimeout(timer);
    timer = setTimeout(() => {
      el.classList.remove('visible');
    }, 3600);
  };
}

function initScrollRevealsAndTilt() {
  const reveals = Array.from(document.querySelectorAll('.reveal-3d'));
  const revealVisible = () => {
    const triggerY = window.innerHeight * 0.96;
    reveals.forEach((el) => {
      if (!el.classList.contains('in-view') && el.getBoundingClientRect().top <= triggerY) {
        el.classList.add('in-view');
      }
    });
  };

  if ('IntersectionObserver' in window) {
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('in-view');
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.04 }
    );
    reveals.forEach((el) => obs.observe(el));
    window.addEventListener('scroll', revealVisible, { passive: true });
    revealVisible();
  } else {
    reveals.forEach((el) => el.classList.add('in-view'));
  }

  document.querySelectorAll('[data-tilt-card]').forEach((card) => {
    card.addEventListener('mousemove', (e) => {
      const rect = card.getBoundingClientRect();
      const nx = (e.clientX - rect.left) / rect.width - 0.5;
      const ny = (e.clientY - rect.top) / rect.height - 0.5;
      card.style.transform = `perspective(1100px) rotateX(${(-ny * 5).toFixed(2)}deg) rotateY(${(
        nx * 6
      ).toFixed(2)}deg) translateY(-2px)`;
    });
    card.addEventListener('mouseleave', () => {
      card.style.transform = 'perspective(1100px) rotateX(0deg) rotateY(0deg) translateY(0px)';
    });
  });
}

function initMobileNav() {
  const btn = document.getElementById('btn-mobile-menu');
  const drawer = document.getElementById('mobile-nav-drawer');
  if (!btn || !drawer) return;

  const setOpen = (open) => {
    drawer.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
  };

  btn.addEventListener('click', () => setOpen(drawer.hidden));
  drawer.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', () => setOpen(false));
  });
  document.addEventListener('click', (e) => {
    if (!drawer.hidden && !drawer.contains(e.target) && !btn.contains(e.target)) {
      setOpen(false);
    }
  });
}

async function bootstrap() {
  const showToast = createToast();

  // Navbar adapts smoothly from botanical dark hero to sunlit linen sections
  const nav = document.getElementById('site-nav');
  const heroRunway = document.getElementById('hero-runway');
  const syncNav = () => {
    const scrolledPastHero = heroRunway
      ? heroRunway.getBoundingClientRect().bottom <= 84
      : window.scrollY > 400;
    nav.classList.toggle('scrolled', scrolledPastHero);
  };
  window.addEventListener('scroll', syncNav, { passive: true });
  syncNav();
  initMobileNav();

  // 1. Initialize 3D Hover-Exploding Healthy Bowl Hero + Section 3D Reveals
  initExplodeHero();
  initScrollRevealsAndTilt();

  // 2. Initialize Smooth 3D Page-Turning Menu Book
  const menuBook = createMenuBook();

  // 3. Load Live Bengaluru Menu (in INR) from Flask Backend
  try {
    const menu = await api.getMenu();
    menuBook.render(menu);
  } catch (err) {
    console.error('Could not reach Caffora backend:', err);
    showToast('Menu temporarily offline — retrying connection shortly', 'err');
  }

  // 4. Quick Time Slot Buttons & Indiranagar Table Reservation Form
  const dateInput = document.getElementById('res-date');
  const timeInput = document.getElementById('res-time');
  const slotBtns = Array.from(document.querySelectorAll('.time-slot-btn'));

  if (dateInput && !dateInput.value) {
    const tomorrow = new Date(Date.now() + 86400000);
    dateInput.value = tomorrow.toISOString().split('T')[0];
  }

  slotBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      timeInput.value = btn.dataset.slot;
      slotBtns.forEach((b) => b.classList.toggle('active', b === btn));
    });
  });

  timeInput.addEventListener('input', () => {
    slotBtns.forEach((b) => b.classList.toggle('active', b.dataset.slot === timeInput.value));
  });

  const resForm = document.getElementById('reservation-form');
  const resStatus = document.getElementById('res-status');
  const submitBtn = resForm.querySelector('button[type="submit"]');
  const tracker = createBookingTracker(showToast);

  resForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const guestName = document.getElementById('res-name').value.trim();
    const guestPhone = document.getElementById('res-phone').value.trim();
    const guestEmail = document.getElementById('res-email').value.trim();

    if (guestName.length < 2) {
      resStatus.className = 'form-status err';
      resStatus.textContent = 'Please enter your full name.';
      return;
    }
    if (guestPhone.replace(/\D/g, '').length < 7) {
      resStatus.className = 'form-status err';
      resStatus.textContent = 'Please enter a valid phone number.';
      return;
    }

    resStatus.className = 'form-status';
    resStatus.textContent = 'Submitting reservation request...';
    if (submitBtn) submitBtn.disabled = true;

    try {
      const result = await api.createReservation({
        guest_name: guestName,
        guest_phone: guestPhone,
        guest_email: guestEmail,
        date_str: dateInput.value,
        time_str: timeInput.value,
        party_size: Number(document.getElementById('res-party').value),
        seating_pref: document.getElementById('res-seating').value,
        notes: document.getElementById('res-notes').value.trim(),
      });
      const r = result.reservation;
      resStatus.className = 'form-status ok';
      const emailHint = result.customer_email_sent
        ? 'Confirmation email sent with your private tracking link.'
        : 'Saved — track live status below or enable browser notifications.';
      resStatus.textContent = `Request received (${r.reservation_code}) · Status: Pending confirmation for ${r.party_size} guests on ${r.date_str} at ${r.time_str}. ${emailHint}`;
      resForm.reset();
      dateInput.value = new Date(Date.now() + 86400000).toISOString().split('T')[0];
      timeInput.value = '09:30';
      slotBtns.forEach((b) => b.classList.toggle('active', b.dataset.slot === '09:30'));
      tracker.activateTracking({
        token: result.tracking_token || '',
        view: '',
        reservation: r,
        announcePopup: true,
      });
    } catch (err) {
      resStatus.className = 'form-status err';
      resStatus.textContent = err.message;
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });
}

function urlBase64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replaceAll('-', '+').replaceAll('_', '/');
  const rawData = window.atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i += 1) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

function createBookingTracker(showToast) {
  const TRACK_KEY = 'caffora_booking_track';
  const trackerBox = document.getElementById('booking-tracker-box');
  const codeEl = document.getElementById('tracker-code');
  const pillEl = document.getElementById('tracker-status-pill');
  const detailsEl = document.getElementById('tracker-details');
  const explainEl = document.getElementById('tracker-explain');
  const noteEl = document.getElementById('tracker-note');
  const pushBtn = document.getElementById('btn-enable-push');
  const clearBtn = document.getElementById('btn-tracker-clear');
  const liveHintEl = document.getElementById('tracker-live-hint');

  const toggleLookupBtn = document.getElementById('btn-toggle-lookup');
  const lookupForm = document.getElementById('booking-lookup-form');
  const lookupCodeInput = document.getElementById('lookup-code');
  const lookupEmailInput = document.getElementById('lookup-email');
  const lookupStatusEl = document.getElementById('lookup-status');

  // Floating colour-coded framed message box popup
  const popupEl = document.getElementById('booking-alert-popup');
  const popupIconEl = document.getElementById('popup-icon');
  const popupKickerEl = document.getElementById('popup-kicker');
  const popupTitleEl = document.getElementById('popup-title');
  const popupCodeEl = document.getElementById('popup-code');
  const popupMsgEl = document.getElementById('popup-message');
  const popupNoteEl = document.getElementById('popup-note');
  const popupCloseBtn = document.getElementById('popup-close');
  const popupDismissBtn = document.getElementById('popup-dismiss-btn');
  const popupViewBtn = document.getElementById('popup-view-btn');

  let popupHideTimer = null;

  const STATUS_COPY = {
    pending: {
      icon: '⏳',
      kicker: 'Booking Received',
      title: 'Request Pending Review',
      label: 'Pending Review',
      explain: 'Our Indiranagar host desk has received your request and will update you shortly.',
    },
    waitlisted: {
      icon: '◔',
      kicker: 'Priority Waitlist',
      title: 'Added to Priority Waitlist',
      label: 'Priority Waitlist',
      explain: 'Tables are currently full for this slot — you are on our priority waiting list and will be alerted immediately if a table opens.',
    },
    confirmed: {
      icon: '✓',
      kicker: 'Reservation Confirmed',
      title: 'Your Table Is Confirmed!',
      label: 'Confirmed',
      explain: 'Your table is confirmed! Please arrive 5 minutes prior to your seating time.',
    },
    rejected: {
      icon: '!',
      kicker: 'Booking Update',
      title: 'Slot Unavailable',
      label: 'Unavailable',
      explain: 'Unfortunately all tables were full for this time slot. You can request another slot above.',
    },
    cancelled: {
      icon: '—',
      kicker: 'Reservation Cancelled',
      title: 'Booking Cancelled',
      label: 'Cancelled',
      explain: 'This reservation has been marked cancelled.',
    },
  };

  let activeCreds = loadStoredCreds();
  let activeEventSource = null;
  let pollTimer = null;
  let lastKnownStatus = activeCreds && activeCreds.lastStatus ? String(activeCreds.lastStatus) : '';

  function hideBookingPopup() {
    clearTimeout(popupHideTimer);
    popupEl.classList.remove('visible');
    setTimeout(() => {
      if (!popupEl.classList.contains('visible')) {
        popupEl.hidden = true;
      }
    }, 300);
  }

  function showBookingPopup(res) {
    if (!res) return;
    const status = String(res.status || 'pending').toLowerCase();
    const meta = STATUS_COPY[status] || STATUS_COPY.pending;

    popupEl.className = `booking-alert-popup status-${status}`;
    popupEl.hidden = false;
    popupIconEl.textContent = meta.icon;
    popupKickerEl.textContent = meta.kicker;
    popupTitleEl.textContent = meta.title;
    popupCodeEl.textContent = res.reservation_code;
    popupMsgEl.textContent = `${res.date_str} at ${res.time_str} · ${res.party_size} guests (${res.seating_pref}). ${meta.explain}`;

    if (res.admin_note) {
      popupNoteEl.hidden = false;
      popupNoteEl.textContent = `Note from Caffora: "${res.admin_note}"`;
    } else {
      popupNoteEl.hidden = true;
      popupNoteEl.textContent = '';
    }

    requestAnimationFrame(() => {
      popupEl.classList.add('visible');
    });

    clearTimeout(popupHideTimer);
    popupHideTimer = setTimeout(() => {
      hideBookingPopup();
    }, 15000);
  }

  popupCloseBtn.addEventListener('click', hideBookingPopup);
  popupDismissBtn.addEventListener('click', hideBookingPopup);
  popupViewBtn.addEventListener('click', () => {
    hideBookingPopup();
    trackerBox.hidden = false;
    trackerBox.scrollIntoView({ behavior: 'smooth', block: 'center' });
  });

  function loadStoredCreds() {
    try {
      const raw = localStorage.getItem(TRACK_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch {
      return null;
    }
  }

  function saveStoredCreds(creds) {
    activeCreds = creds;
    try {
      if (creds) {
        localStorage.setItem(TRACK_KEY, JSON.stringify(creds));
      } else {
        localStorage.removeItem(TRACK_KEY);
      }
    } catch {
      // Ignore storage failures in restricted browsing contexts
    }
  }

  function closeStream() {
    if (activeEventSource) {
      activeEventSource.close();
      activeEventSource = null;
    }
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function renderStatus(res, { forcePopup = false } = {}) {
    if (!res) return;
    const status = String(res.status || 'pending').toLowerCase();
    const meta = STATUS_COPY[status] || STATUS_COPY.pending;
    const isTerminal = status === 'rejected' || status === 'cancelled';
    const statusChanged = Boolean(lastKnownStatus && lastKnownStatus !== status);

    lastKnownStatus = status;
    if (activeCreds) {
      saveStoredCreds({ ...activeCreds, lastStatus: status });
    }

    trackerBox.hidden = false;
    trackerBox.className = `tracker-card status-${status}`;
    codeEl.textContent = res.reservation_code;
    pillEl.className = `tracker-status-pill ${status}`;
    pillEl.textContent = meta.label;
    detailsEl.textContent = `${res.date_str} at ${res.time_str} · ${res.party_size} guests · ${res.seating_pref}`;
    explainEl.textContent = meta.explain;

    if (res.admin_note) {
      noteEl.hidden = false;
      noteEl.textContent = `Note from Caffora: ${res.admin_note}`;
    } else {
      noteEl.hidden = true;
      noteEl.textContent = '';
    }

    if (forcePopup || statusChanged) {
      showBookingPopup(res);
    }

    const pushSupported =
      'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;
    if (!pushSupported || isTerminal) {
      pushBtn.hidden = true;
    } else {
      pushBtn.hidden = false;
      if (activeCreds && activeCreds.pushEnabledFor === res.reservation_code) {
        pushBtn.disabled = true;
        pushBtn.textContent = 'Browser Alerts Enabled';
      } else {
        pushBtn.disabled = false;
        pushBtn.textContent = 'Notify Me in This Browser';
      }
    }

    if (isTerminal) {
      liveHintEl.textContent = 'Final booking state recorded';
      closeStream();
    } else {
      liveHintEl.textContent = 'Live status sync active (auto-updates if owner responds)';
    }
  }

  function connectStream(creds) {
    closeStream();
    if (!creds || (!creds.token && !creds.view)) return;
    if ('EventSource' in window) {
      const params = new URLSearchParams();
      if (creds.token) params.set('token', creds.token);
      else if (creds.view) params.set('view', creds.view);

      const es = new EventSource(`${API_BASE_URL}/api/reservations/events?${params.toString()}`);
      activeEventSource = es;
      es.addEventListener('status', (ev) => {
        try {
          const res = JSON.parse(ev.data);
          renderStatus(res);
        } catch {
          // Ignore malformed SSE ping frames
        }
      });
      es.onerror = () => {
        if (es.readyState === EventSource.CLOSED) {
          liveHintEl.textContent = 'Live status check active (auto-refreshing)';
        }
      };
    }

    // Resilient fallback poll every 12s while non-terminal tracker is open
    pollTimer = setInterval(async () => {
      if (!activeCreds || (!activeCreds.token && !activeCreds.view)) return;
      try {
        const res = await api.getReservationStatus({
          token: activeCreds.token || '',
          view: activeCreds.view || '',
        });
        renderStatus(res.reservation);
      } catch {
        // Ignore transient network blips
      }
    }, 12000);
  }

  async function activateTracking({ token = '', view = '', reservation = null, announcePopup = false }) {
    const prevStored = loadStoredCreds();
    const sameToken = prevStored && ((token && prevStored.token === token) || (view && prevStored.view === view));
    lastKnownStatus = sameToken && prevStored.lastStatus ? String(prevStored.lastStatus) : '';

    saveStoredCreds({
      token,
      view,
      reservation_code: reservation ? reservation.reservation_code : prevStored?.reservation_code || '',
      lastStatus: lastKnownStatus || (reservation ? String(reservation.status || '').toLowerCase() : ''),
      pushEnabledFor: sameToken ? prevStored?.pushEnabledFor || '' : '',
    });

    if (reservation) {
      renderStatus(reservation, { forcePopup: announcePopup });
    }
    try {
      const data = await api.getReservationStatus({ token, view });
      renderStatus(data.reservation, { forcePopup: announcePopup && !reservation });
      connectStream(activeCreds);
    } catch {
      if (!reservation) {
        saveStoredCreds(null);
        trackerBox.hidden = true;
      }
    }
  }

  toggleLookupBtn.addEventListener('click', () => {
    lookupForm.hidden = !lookupForm.hidden;
    lookupStatusEl.textContent = '';
  });

  clearBtn.addEventListener('click', () => {
    closeStream();
    hideBookingPopup();
    saveStoredCreds(null);
    lastKnownStatus = '';
    trackerBox.hidden = true;
  });

  lookupForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const code = lookupCodeInput.value.trim().toUpperCase();
    const email = lookupEmailInput.value.trim();
    lookupStatusEl.className = 'form-status';
    lookupStatusEl.textContent = 'Checking secure booking status...';
    try {
      const data = await api.lookupReservation(code, email);
      lookupStatusEl.textContent = '';
      lookupForm.hidden = true;
      lastKnownStatus = String(data.reservation.status || '').toLowerCase();
      saveStoredCreds({
        token: '',
        view: data.view_token,
        reservation_code: data.reservation.reservation_code,
        lastStatus: lastKnownStatus,
        pushEnabledFor: '',
      });
      renderStatus(data.reservation, { forcePopup: true });
      connectStream(activeCreds);
    } catch (err) {
      lookupStatusEl.className = 'form-status err';
      lookupStatusEl.textContent = err.message;
    }
  });

  pushBtn.addEventListener('click', async () => {
    if (!activeCreds || (!activeCreds.token && !activeCreds.view)) return;
    pushBtn.disabled = true;
    pushBtn.textContent = 'Enabling Alerts...';
    try {
      const permission = await Notification.requestPermission();
      if (permission !== 'granted') {
        pushBtn.disabled = false;
        pushBtn.textContent = 'Notify Me in This Browser';
        showToast('Please allow notifications in your browser prompt to receive table alerts.');
        return;
      }

      const reg = await navigator.serviceWorker.register('/sw.js');
      await navigator.serviceWorker.ready;
      const { public_key } = await api.getVapidPublicKey();
      const existingSub = await reg.pushManager.getSubscription();
      const subscription =
        existingSub ||
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(public_key),
        }));

      await api.subscribePush({
        trackingToken: activeCreds.token || '',
        viewToken: activeCreds.view || '',
        subscription: subscription.toJSON(),
      });

      saveStoredCreds({
        ...activeCreds,
        pushEnabledFor: codeEl.textContent.trim(),
      });
      pushBtn.disabled = true;
      pushBtn.textContent = 'Browser Alerts Enabled';
      showToast('Browser notifications enabled — we will alert you when your table updates.', 'ok');
    } catch (err) {
      pushBtn.disabled = false;
      pushBtn.textContent = 'Notify Me in This Browser';
      showToast(err.message || 'Could not enable browser alerts on this origin.', 'err');
    }
  });

  const urlParams = new URLSearchParams(window.location.search);
  const urlToken = (urlParams.get('booking') || '').trim();
  const urlCode = (urlParams.get('code') || '').trim().toUpperCase();
  if (urlToken) {
    window.history.replaceState({}, '', `${window.location.pathname}#visit-section`);
    activateTracking({ token: urlToken, view: '', announcePopup: true });
  } else if (urlCode) {
    window.history.replaceState({}, '', `${window.location.pathname}#visit-section`);
    lookupForm.hidden = false;
    lookupCodeInput.value = urlCode;
    if (activeCreds && (activeCreds.token || activeCreds.view)) {
      activateTracking(activeCreds);
    }
  } else if (activeCreds && (activeCreds.token || activeCreds.view)) {
    activateTracking(activeCreds);
  }

  return { activateTracking };
}

bootstrap();
