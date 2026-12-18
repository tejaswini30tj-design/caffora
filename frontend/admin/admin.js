/**
 * Caffora Private Owner Admin Dashboard Controller
 * Enforces server-verified sessions, CSRF protection, full Menu + Cloudinary/local
 * image management, Category management, Reservation workflow, and Profile controls.
 */

import { API_BASE_URL, formatINR, resolveImageUrl } from '/js/config.js';

const STORAGE_TOKEN = 'caffora_admin_token';
const STORAGE_CSRF = 'caffora_admin_csrf';

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function redirectToLogin() {
  sessionStorage.removeItem(STORAGE_TOKEN);
  sessionStorage.removeItem(STORAGE_CSRF);
  window.location.replace('/admin/login/');
}

function showToast(msg) {
  const el = document.getElementById('admin-toast');
  el.textContent = msg;
  el.classList.add('visible');
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.remove('visible'), 3200);
}

async function adminFetch(path, options = {}, retries = 2) {
  const token = sessionStorage.getItem(STORAGE_TOKEN);
  const csrf = sessionStorage.getItem(STORAGE_CSRF);
  const method = (options.method || 'GET').toUpperCase();

  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (!options.isFormData && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }
  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && csrf) {
    headers['X-CSRF-Token'] = csrf;
  }

  let res;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      ...options,
      method,
      headers,
      credentials: 'include',
    });
  } catch (err) {
    if (retries > 0 && method === 'GET') {
      await new Promise((r) => setTimeout(r, 1800));
      return adminFetch(path, options, retries - 1);
    }
    throw err;
  }

  if ([502, 503, 504].includes(res.status) && retries > 0) {
    await new Promise((r) => setTimeout(r, 1800));
    return adminFetch(path, options, retries - 1);
  }

  if (res.status === 401 && path !== '/api/admin/login') {
    redirectToLogin();
    throw new Error('Session expired. Please sign in again.');
  }

  const payload = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(payload.error || `Request failed (${res.status})`);
  }
  return payload;
}

const state = {
  admin: null,
  sessionExpires: '',
  activeView: 'dashboard',
  overview: null,
  categories: [],
  items: [],
  reservations: [],
  menuMeta: null,
};

const modalBackdrop = document.getElementById('modal-backdrop');
const modalCard = document.getElementById('modal-card');

function openModal(html) {
  modalCard.innerHTML = html;
  modalBackdrop.classList.add('open');
}

function closeModal() {
  modalBackdrop.classList.remove('open');
  modalCard.innerHTML = '';
}

modalBackdrop.addEventListener('click', (e) => {
  if (e.target === modalBackdrop) closeModal();
});

// ---------------------------------------------------------------------------
// Navigation & Responsive Drawer
// ---------------------------------------------------------------------------
const sidebar = document.getElementById('admin-sidebar');
const scrim = document.getElementById('sidebar-scrim');

function toggleMobileSidebar(force) {
  const next = force !== undefined ? force : !sidebar.classList.contains('open');
  sidebar.classList.toggle('open', next);
  scrim.classList.toggle('open', next);
}

document.getElementById('btn-mobile-nav').addEventListener('click', () => toggleMobileSidebar());
scrim.addEventListener('click', () => toggleMobileSidebar(false));

const VIEW_TITLES = {
  dashboard: 'Dashboard',
  menu: 'Menu',
  categories: 'Categories',
  reservations: 'Reservations',
  profile: 'Admin Profile',
};

function switchView(viewName) {
  state.activeView = viewName;
  document.getElementById('topbar-title').textContent = VIEW_TITLES[viewName] || 'Dashboard';

  document.querySelectorAll('.sidebar-btn[data-view]').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === viewName);
  });
  document.querySelectorAll('.admin-panel-view').forEach((sec) => {
    sec.classList.toggle('active', sec.id === `view-${viewName}`);
  });
  toggleMobileSidebar(false);

  if (viewName === 'dashboard') loadOverview();
  if (viewName === 'menu') loadMenuView();
  if (viewName === 'categories') loadCategoriesView();
  if (viewName === 'reservations') loadReservationsView();
  if (viewName === 'profile') renderProfileView();
}

document.querySelectorAll('.sidebar-btn[data-view]').forEach((btn) => {
  btn.addEventListener('click', () => switchView(btn.dataset.view));
});

// ---------------------------------------------------------------------------
// Notifications Bell & Overview
// ---------------------------------------------------------------------------
const notifBellBtn = document.getElementById('btn-notif-bell');
const notifPopover = document.getElementById('notif-popover');

notifBellBtn.addEventListener('click', (e) => {
  e.stopPropagation();
  notifPopover.classList.toggle('open');
});
document.addEventListener('click', (e) => {
  if (!notifPopover.contains(e.target) && e.target !== notifBellBtn) {
    notifPopover.classList.remove('open');
  }
});

async function markAllNotificationsRead() {
  await adminFetch('/api/admin/notifications/read-all', { method: 'POST' });
  await loadOverview();
  showToast('Notifications marked as read');
}

document.getElementById('btn-mark-all-read').addEventListener('click', markAllNotificationsRead);
document.getElementById('btn-overview-read-all').addEventListener('click', markAllNotificationsRead);

async function loadOverview() {
  try {
    const data = await adminFetch('/api/admin/overview');
    state.overview = data;
    const s = data.stats;

    // Pending badge in sidebar & notification bell badge
    const pendBadge = document.getElementById('nav-pending-badge');
    pendBadge.hidden = s.pending_reservations === 0;
    pendBadge.textContent = String(s.pending_reservations);

    const bellCount = document.getElementById('notif-bell-count');
    bellCount.hidden = s.unread_notifications === 0;
    bellCount.textContent = String(s.unread_notifications);

    // KPI Cards
    document.getElementById('kpi-grid').innerHTML = `
      <div class="kpi-card">
        <div class="kpi-label">Total Menu Items</div>
        <div class="kpi-value">${s.total_items}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Available Items</div>
        <div class="kpi-value accent-sage">${s.available_items}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Sold-Out Items</div>
        <div class="kpi-value accent-terracotta">${s.sold_out_items}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Total Reservations</div>
        <div class="kpi-value">${s.total_reservations}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Pending Bookings</div>
        <div class="kpi-value accent-terracotta">${s.pending_reservations}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Waitlisted Bookings</div>
        <div class="kpi-value" style="color:var(--terracotta);">${s.waitlisted_reservations || 0}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Confirmed Bookings</div>
        <div class="kpi-value accent-sage">${s.confirmed_reservations}</div>
      </div>
    `;

    // Recent Reservations
    const recResEl = document.getElementById('overview-recent-res');
    recResEl.innerHTML = data.recent_reservations.length
      ? data.recent_reservations
          .map(
            (r) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:9px 0;border-bottom:1px solid rgba(29,38,31,0.08);gap:10px;">
            <div>
              <strong>${escapeHtml(r.guest_name)}</strong>
              <div style="font-size:0.78rem;color:var(--ink-dark-muted);">
                ${escapeHtml(r.date_str)} &middot; ${escapeHtml(r.time_str)} &middot; ${r.party_size} guests
              </div>
            </div>
            <span class="status-pill ${escapeHtml(r.status)}">${escapeHtml(r.status)}</span>
          </div>
        `
          )
          .join('')
      : `<p style="font-size:0.86rem;color:var(--ink-dark-muted);">No table bookings yet.</p>`;

    // Recent Menu Updates
    const recMenuEl = document.getElementById('overview-recent-menu');
    recMenuEl.innerHTML = data.recent_menu_updates.length
      ? data.recent_menu_updates
          .map(
            (it) => `
          <div style="display:flex;justify-content:space-between;align-items:center;padding:9px 0;border-bottom:1px solid rgba(29,38,31,0.08);gap:10px;">
            <div>
              <strong>${escapeHtml(it.name)}</strong>
              <div style="font-size:0.78rem;color:var(--ink-dark-muted);">
                ${escapeHtml(it.category_name)} &middot; ${formatINR(it.price)}
              </div>
            </div>
            <span class="status-pill ${it.available ? 'available' : 'sold-out'}">
              ${it.available ? 'Available' : 'Sold Out'}
            </span>
          </div>
        `
          )
          .join('')
      : `<p style="font-size:0.86rem;color:var(--ink-dark-muted);">No menu items yet.</p>`;

    // Notifications list (both overview & bell popover)
    const notifHtml = data.notifications.length
      ? data.notifications
          .map(
            (n) => `
          <div class="notif-item ${n.is_read ? '' : 'unread'}" data-notif-id="${n.id}">
            <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
              <strong>${escapeHtml(n.title)}</strong>
              ${
                n.is_read
                  ? ''
                  : `<button type="button" class="btn-sm" data-mark-read="${n.id}">Mark Read</button>`
              }
            </div>
            <div style="color:var(--ink-dark-muted);margin-top:3px;">${escapeHtml(n.message)}</div>
          </div>
        `
          )
          .join('')
      : `<p style="font-size:0.84rem;color:var(--ink-dark-muted);margin:6px 0;">No notifications yet.</p>`;

    document.getElementById('overview-notifications').innerHTML = notifHtml;
    document.getElementById('notif-popover-list').innerHTML = notifHtml;

    document.querySelectorAll('[data-mark-read]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await adminFetch(`/api/admin/notifications/${btn.dataset.markRead}/read`, {
          method: 'PATCH',
        });
        loadOverview();
      });
    });

    document.querySelectorAll('[data-jump-view]').forEach((btn) => {
      btn.addEventListener('click', () => switchView(btn.dataset.jumpView));
    });
  } catch (err) {
    showToast(err.message);
  }
}

// ---------------------------------------------------------------------------
// Menu Management (Items, Search, Filter, Sort, Image Upload)
// ---------------------------------------------------------------------------
async function loadMenuView() {
  const cldNotice = document.getElementById('menu-cloudinary-notice');
  if (cldNotice) {
    if (
      state.overview &&
      state.overview.cloudinary_configured === false &&
      window.location.hostname !== 'localhost' &&
      window.location.hostname !== '127.0.0.1'
    ) {
      cldNotice.hidden = false;
      cldNotice.innerHTML =
        '<strong>Image Storage Notice:</strong> Cloudinary env vars (<code>CLOUDINARY_CLOUD_NAME</code>, <code>CLOUDINARY_API_KEY</code>, <code>CLOUDINARY_API_SECRET</code>) are not configured on Render yet. Uploaded dish photos work until Render restarts — add Cloudinary credentials on Render for permanent image hosting.';
    } else {
      cldNotice.hidden = true;
    }
  }

  const [catData, publicMenu] = await Promise.all([
    adminFetch('/api/admin/categories'),
    adminFetch('/api/menu'),
  ]);
  state.categories = catData.categories || [];
  state.menuMeta = publicMenu.meta || {};

  const catSel = document.getElementById('menu-filter-cat');
  const prevCat = catSel.value;
  catSel.innerHTML = `<option value="">All Categories</option>${state.categories
    .map((c) => `<option value="${c.id}">${escapeHtml(c.name)}</option>`)
    .join('')}`;
  catSel.value = prevCat;

  await refreshMenuTable();
}

async function refreshMenuTable() {
  const q = document.getElementById('menu-search').value.trim();
  const catId = document.getElementById('menu-filter-cat').value;
  const avail = document.getElementById('menu-filter-avail').value;
  const sort = document.getElementById('menu-sort').value;

  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (catId) params.set('category_id', catId);
  if (avail) params.set('available', avail);
  if (sort) params.set('sort', sort);

  const data = await adminFetch(`/api/admin/items?${params.toString()}`);
  state.items = data.items || [];

  const tbody = document.getElementById('menu-table-body');
  if (!state.items.length) {
    tbody.innerHTML = `<tr><td colspan="7" style="text-align:center;padding:28px;color:var(--ink-dark-muted);">No menu items match these filters.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.items
    .map((it) => {
      const imgSrc = resolveImageUrl(it.image_url);
      const thumbHtml = imgSrc
        ? `<img src="${escapeHtml(imgSrc)}" alt="${escapeHtml(it.name)}" class="dish-thumb" onerror="this.outerHTML='<div class=\\'dish-thumb-empty\\'>No Img</div>'" />`
        : `<div class="dish-thumb-empty">No Img</div>`;

      return `
        <tr>
          <td>${thumbHtml}</td>
          <td>
            <strong>${escapeHtml(it.name)}</strong>
            <div style="font-size:0.78rem;color:var(--ink-dark-muted);max-width:290px;">
              ${escapeHtml(it.description || '')}
            </div>
          </td>
          <td>${escapeHtml(it.category_name)}</td>
          <td style="font-family:var(--font-mono);font-weight:600;color:var(--terracotta);">${formatINR(it.price)}</td>
          <td>
            <button type="button" class="status-pill ${it.available ? 'available' : 'sold-out'}" data-toggle-avail="${it.id}">
              ${it.available ? 'Available' : 'Sold Out'}
            </button>
          </td>
          <td>
            <button type="button" class="status-pill ${it.featured ? 'featured' : ''}" data-toggle-feat="${it.id}">
              ${it.featured ? 'Featured' : 'Standard'}
            </button>
          </td>
          <td>
            <div class="actions-cluster">
              <button type="button" class="btn-sm" data-edit-item="${it.id}">Edit</button>
              <button type="button" class="btn-sm danger" data-del-item="${it.id}">Delete</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join('');

  tbody.querySelectorAll('[data-toggle-avail]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.toggleAvail);
      const item = state.items.find((x) => x.id === id);
      await adminFetch(`/api/admin/items/${id}/availability`, {
        method: 'PATCH',
        body: JSON.stringify({ available: !item.available }),
      });
      await refreshMenuTable();
      loadOverview();
      showToast(`${item.name} marked ${!item.available ? 'Available' : 'Sold Out'}`);
    });
  });

  tbody.querySelectorAll('[data-toggle-feat]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.toggleFeat);
      const item = state.items.find((x) => x.id === id);
      await adminFetch(`/api/admin/items/${id}/featured`, {
        method: 'PATCH',
        body: JSON.stringify({ featured: !item.featured }),
      });
      await refreshMenuTable();
      showToast(`${item.name} ${!item.featured ? 'featured' : 'unfeatured'}`);
    });
  });

  tbody.querySelectorAll('[data-edit-item]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const item = state.items.find((x) => x.id === Number(btn.dataset.editItem));
      if (item) openItemModal(item);
    });
  });

  tbody.querySelectorAll('[data-del-item]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.delItem);
      const item = state.items.find((x) => x.id === id);
      if (!confirm(`Delete "${item.name}" permanently from the menu?`)) return;
      await adminFetch(`/api/admin/items/${id}`, { method: 'DELETE' });
      await refreshMenuTable();
      loadOverview();
      showToast(`Deleted "${item.name}"`);
    });
  });
}

let searchDebounce = null;
document.getElementById('menu-search').addEventListener('input', () => {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(refreshMenuTable, 220);
});
['menu-filter-cat', 'menu-filter-avail', 'menu-sort'].forEach((id) => {
  document.getElementById(id).addEventListener('change', refreshMenuTable);
});

document.getElementById('btn-add-item').addEventListener('click', () => openItemModal(null));

function openItemModal(existing) {
  if (!state.categories.length) {
    showToast('Create a category first before adding items.');
    return;
  }
  let uploadedUrl = existing ? existing.image_url || '' : '';
  let uploadedKey = existing ? existing.image_storage_key || '' : '';

  const catOptions = state.categories
    .map(
      (c) =>
        `<option value="${c.id}" ${
          existing && existing.category_id === c.id ? 'selected' : ''
        }>${escapeHtml(c.name)}</option>`
    )
    .join('');

  const resolvedPreview = resolveImageUrl(uploadedUrl);

  openModal(`
    <div class="modal-head">
      <h3>${existing ? `Edit Dish` : 'Add New Menu Item'}</h3>
      <button type="button" class="btn-close" id="modal-close">&times;</button>
    </div>
    <form id="modal-item-form">
      <div class="form-grid-2">
        <div class="field-group">
          <label for="m-item-cat">Category</label>
          <select class="field-select" id="m-item-cat" required>${catOptions}</select>
        </div>
        <div class="field-group">
          <label for="m-item-price">Price (&#8377; INR)</label>
          <input class="field-input" id="m-item-price" type="number" step="1" min="0" required value="${
            existing ? existing.price : '320'
          }" />
        </div>
      </div>

      <div class="field-group">
        <label for="m-item-name">Food / Drink Name</label>
        <input class="field-input" id="m-item-name" required value="${
          existing ? escapeHtml(existing.name) : ''
        }" placeholder="Millet & Avocado Harvest Bowl" />
      </div>

      <div class="field-group">
        <label for="m-item-desc">Description</label>
        <input class="field-input" id="m-item-desc" value="${
          existing ? escapeHtml(existing.description) : ''
        }" placeholder="Ingredients, tasting notes, and dietary care..." />
      </div>

      <div class="form-grid-2">
        <div class="field-group">
          <label for="m-item-badge">Dietary / Highlight Tag</label>
          <input class="field-input" id="m-item-badge" value="${
            existing ? escapeHtml(existing.badge) : ''
          }" placeholder="Vegan · GF" />
        </div>
        <div class="field-group">
          <label for="m-item-spec">Portion / Brew Spec</label>
          <input class="field-input" id="m-item-spec" value="${
            existing ? escapeHtml(existing.brew_spec) : ''
          }" placeholder="280g · High Protein" />
        </div>
      </div>

      <div class="field-group">
        <label>Food Photograph (JPG, JPEG, PNG, WebP · Max 5 MB)</label>
        <div class="upload-zone">
          <img
            id="m-img-preview"
            src="${escapeHtml(resolvedPreview)}"
            alt="Preview"
            class="upload-preview"
            style="${resolvedPreview ? '' : 'display:none;'}"
          />
          <div style="flex:1;min-width:190px;">
            <input type="file" id="m-item-file" accept=".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp" />
            <div style="display:flex;gap:8px;margin-top:8px;align-items:center;">
              <button type="button" class="btn-sm danger" id="m-btn-remove-img" style="${
                resolvedPreview ? '' : 'display:none;'
              }">Remove Photograph</button>
              <span id="m-upload-state" style="font-size:0.78rem;color:var(--ink-dark-muted);"></span>
            </div>
          </div>
        </div>
      </div>

      <div class="checkbox-row">
        <label class="checkbox-label">
          <input type="checkbox" id="m-item-avail" ${!existing || existing.available ? 'checked' : ''} />
          <span>Available for Guests</span>
        </label>
        <label class="checkbox-label">
          <input type="checkbox" id="m-item-feat" ${existing && existing.featured ? 'checked' : ''} />
          <span>Feature on Menu</span>
        </label>
      </div>

      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button type="button" class="btn-ghost-dark" id="m-btn-cancel">Cancel</button>
        <button type="submit" class="btn-primary" id="m-btn-save">
          ${existing ? 'Save Changes' : 'Create Menu Item'}
        </button>
      </div>
      <div class="form-status" id="m-item-status"></div>
    </form>
  `);

  document.getElementById('modal-close').addEventListener('click', closeModal);
  document.getElementById('m-btn-cancel').addEventListener('click', closeModal);

  const fileInput = document.getElementById('m-item-file');
  const previewImg = document.getElementById('m-img-preview');
  const removeBtn = document.getElementById('m-btn-remove-img');
  const uploadState = document.getElementById('m-upload-state');
  const saveBtn = document.getElementById('m-btn-save');

  fileInput.addEventListener('change', async () => {
    const file = fileInput.files?.[0];
    if (!file) return;
    if (file.size > 5 * 1024 * 1024) {
      uploadState.textContent = 'File exceeds 5 MB limit.';
      fileInput.value = '';
      return;
    }

    // Immediate local object URL preview + real backend upload
    const localObjUrl = URL.createObjectURL(file);
    previewImg.src = localObjUrl;
    previewImg.style.display = 'block';
    uploadState.textContent = 'Uploading image...';
    saveBtn.disabled = true;

    try {
      const fd = new FormData();
      fd.append('image', file);
      const uploaded = await adminFetch('/api/admin/upload-image', {
        method: 'POST',
        body: fd,
        isFormData: true,
      });
      uploadedUrl = uploaded.image_url;
      uploadedKey = uploaded.image_storage_key;
      previewImg.src = resolveImageUrl(uploadedUrl);
      removeBtn.style.display = 'inline-block';
      uploadState.textContent = 'Photograph ready.';
    } catch (err) {
      uploadState.textContent = err.message;
      previewImg.style.display = uploadedUrl ? 'block' : 'none';
      previewImg.src = resolveImageUrl(uploadedUrl);
    } finally {
      saveBtn.disabled = false;
    }
  });

  removeBtn.addEventListener('click', () => {
    uploadedUrl = '';
    uploadedKey = '';
    fileInput.value = '';
    previewImg.style.display = 'none';
    previewImg.src = '';
    removeBtn.style.display = 'none';
    uploadState.textContent = 'Photograph removed (save to apply).';
  });

  document.getElementById('modal-item-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById('m-item-status');
    saveBtn.disabled = true;
    const payload = {
      category_id: Number(document.getElementById('m-item-cat').value),
      name: document.getElementById('m-item-name').value.trim(),
      price: Number(document.getElementById('m-item-price').value),
      description: document.getElementById('m-item-desc').value.trim(),
      badge: document.getElementById('m-item-badge').value.trim(),
      brew_spec: document.getElementById('m-item-spec').value.trim(),
      image_url: uploadedUrl,
      image_storage_key: uploadedKey,
      available: document.getElementById('m-item-avail').checked,
      featured: document.getElementById('m-item-feat').checked,
    };

    try {
      if (existing) {
        await adminFetch(`/api/admin/items/${existing.id}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        showToast(`Updated "${payload.name}"`);
      } else {
        await adminFetch('/api/admin/items', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        showToast(`Added "${payload.name}" to Menu`);
      }
      closeModal();
      await refreshMenuTable();
      loadOverview();
    } catch (err) {
      statusEl.className = 'form-status err';
      statusEl.textContent = err.message;
    } finally {
      saveBtn.disabled = false;
    }
  });
}

document.getElementById('btn-open-meta-modal').addEventListener('click', () => {
  const m = state.menuMeta || {};
  openModal(`
    <div class="modal-head">
      <h3>Menu Cover Details</h3>
      <button type="button" class="btn-close" id="modal-close">&times;</button>
    </div>
    <form id="modal-meta-form">
      <div class="field-group">
        <label for="mm-title">Menu Title</label>
        <input class="field-input" id="mm-title" required value="${escapeHtml(m.book_title)}" />
      </div>
      <div class="field-group">
        <label for="mm-sub">Subtitle</label>
        <input class="field-input" id="mm-sub" value="${escapeHtml(m.book_subtitle)}" />
      </div>
      <div class="field-group">
        <label for="mm-ed">Edition Label</label>
        <input class="field-input" id="mm-ed" value="${escapeHtml(m.edition_label)}" />
      </div>
      <div class="field-group">
        <label for="mm-note">Cover Preface Note</label>
        <input class="field-input" id="mm-note" value="${escapeHtml(m.cover_note)}" />
      </div>
      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button type="button" class="btn-ghost-dark" id="m-btn-cancel">Cancel</button>
        <button type="submit" class="btn-primary">Save Cover Text</button>
      </div>
      <div class="form-status" id="mm-status"></div>
    </form>
  `);
  document.getElementById('modal-close').addEventListener('click', closeModal);
  document.getElementById('m-btn-cancel').addEventListener('click', closeModal);
  document.getElementById('modal-meta-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await adminFetch('/api/admin/menu/meta', {
        method: 'PUT',
        body: JSON.stringify({
          book_title: document.getElementById('mm-title').value,
          book_subtitle: document.getElementById('mm-sub').value,
          edition_label: document.getElementById('mm-ed').value,
          cover_note: document.getElementById('mm-note').value,
        }),
      });
      state.menuMeta = res.menu.meta;
      closeModal();
      showToast('Menu cover updated');
    } catch (err) {
      document.getElementById('mm-status').className = 'form-status err';
      document.getElementById('mm-status').textContent = err.message;
    }
  });
});

// ---------------------------------------------------------------------------
// Categories Management
// ---------------------------------------------------------------------------
async function loadCategoriesView() {
  const data = await adminFetch('/api/admin/categories');
  state.categories = data.categories || [];
  const tbody = document.getElementById('categories-table-body');
  tbody.innerHTML = state.categories
    .map(
      (c) => `
      <tr>
        <td style="font-family:var(--font-mono);">${c.sort_order}</td>
        <td><strong>${escapeHtml(c.name)}</strong></td>
        <td style="color:var(--ink-dark-muted);">${escapeHtml(c.subtitle || '')}</td>
        <td style="font-family:var(--font-mono);">${c.item_count}</td>
        <td>
          <div class="actions-cluster">
            <button type="button" class="btn-sm" data-edit-cat="${c.id}">Edit</button>
            <button type="button" class="btn-sm danger" data-del-cat="${c.id}">Delete</button>
          </div>
        </td>
      </tr>
    `
    )
    .join('');

  tbody.querySelectorAll('[data-edit-cat]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const cat = state.categories.find((x) => x.id === Number(btn.dataset.editCat));
      if (cat) openCategoryModal(cat);
    });
  });

  tbody.querySelectorAll('[data-del-cat]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.delCat);
      const cat = state.categories.find((x) => x.id === id);
      if (!confirm(`Delete category "${cat.name}"?`)) return;
      try {
        await adminFetch(`/api/admin/categories/${id}`, { method: 'DELETE' });
        await loadCategoriesView();
        showToast(`Deleted category "${cat.name}"`);
      } catch (err) {
        showToast(err.message);
      }
    });
  });
}

document.getElementById('btn-add-category').addEventListener('click', () => openCategoryModal(null));

function openCategoryModal(existing) {
  openModal(`
    <div class="modal-head">
      <h3>${existing ? 'Edit Category' : 'Create Menu Category'}</h3>
      <button type="button" class="btn-close" id="modal-close">&times;</button>
    </div>
    <form id="modal-cat-form">
      <div class="field-group">
        <label for="mc-name">Category Name</label>
        <input class="field-input" id="mc-name" required value="${
          existing ? escapeHtml(existing.name) : ''
        }" placeholder="Cold-Pressed Juices" />
      </div>
      <div class="field-group">
        <label for="mc-sub">Subtitle</label>
        <input class="field-input" id="mc-sub" value="${
          existing ? escapeHtml(existing.subtitle) : ''
        }" placeholder="Pressed fresh every morning" />
      </div>
      <div class="field-group">
        <label for="mc-order">Display Order</label>
        <input class="field-input" id="mc-order" type="number" value="${
          existing ? existing.sort_order : state.categories.length
        }" />
      </div>
      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button type="button" class="btn-ghost-dark" id="m-btn-cancel">Cancel</button>
        <button type="submit" class="btn-primary">${existing ? 'Save Category' : 'Create Category'}</button>
      </div>
      <div class="form-status" id="mc-status"></div>
    </form>
  `);
  document.getElementById('modal-close').addEventListener('click', closeModal);
  document.getElementById('m-btn-cancel').addEventListener('click', closeModal);

  document.getElementById('modal-cat-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = {
      name: document.getElementById('mc-name').value.trim(),
      subtitle: document.getElementById('mc-sub').value.trim(),
      sort_order: Number(document.getElementById('mc-order').value || 0),
    };
    try {
      if (existing) {
        await adminFetch(`/api/admin/categories/${existing.id}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        showToast('Category updated');
      } else {
        await adminFetch('/api/admin/categories', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        showToast('Category created');
      }
      closeModal();
      await loadCategoriesView();
    } catch (err) {
      document.getElementById('mc-status').className = 'form-status err';
      document.getElementById('mc-status').textContent = err.message;
    }
  });
}

// ---------------------------------------------------------------------------
// Private Reservation Management
// ---------------------------------------------------------------------------
async function loadReservationsView() {
  const smtpNotice = document.getElementById('res-smtp-notice');
  if (smtpNotice) {
    if (state.overview && state.overview.smtp_configured === false) {
      smtpNotice.hidden = false;
      smtpNotice.innerHTML =
        '<strong>Email Delivery Notice:</strong> <code>SMTP_HOST</code> is not configured in the backend environment yet. Customer Live Tracker &amp; Browser Push still update immediately; configure SMTP credentials for email alerts too.';
    } else {
      smtpNotice.hidden = true;
    }
  }

  const q = document.getElementById('res-search').value.trim();
  const status = document.getElementById('res-filter-status').value;
  const date = document.getElementById('res-filter-date').value;

  const params = new URLSearchParams();
  if (q) params.set('q', q);
  if (status) params.set('status', status);
  if (date) params.set('date', date);

  const data = await adminFetch(`/api/admin/reservations?${params.toString()}`);
  state.reservations = data.reservations || [];

  const tbody = document.getElementById('reservations-table-body');
  if (!state.reservations.length) {
    tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;padding:28px;color:var(--ink-dark-muted);">No reservations match these filters.</td></tr>`;
    return;
  }

  tbody.innerHTML = state.reservations
    .map((r) => {
      const actions = [];
      if (r.status === 'pending' || r.status === 'waitlisted') {
        actions.push(`<button type="button" class="btn-sm confirm" data-res-action="confirmed" data-res-id="${r.id}">Confirm</button>`);
        if (r.status === 'pending') {
          actions.push(`<button type="button" class="btn-sm waitlist" data-res-action="waitlisted" data-res-id="${r.id}">Waitlist</button>`);
        }
        actions.push(`<button type="button" class="btn-sm danger" data-res-action="rejected" data-res-id="${r.id}">Reject</button>`);
      }
      if (r.status === 'pending' || r.status === 'waitlisted' || r.status === 'confirmed') {
        actions.push(`<button type="button" class="btn-sm" data-res-action="cancelled" data-res-id="${r.id}">Cancel</button>`);
      }

      return `
        <tr>
          <td style="font-family:var(--font-mono);font-size:0.78rem;">${escapeHtml(r.reservation_code || `#${r.id}`)}</td>
          <td>
            <strong>${escapeHtml(r.guest_name)}</strong>
            <div style="font-size:0.75rem;color:var(--ink-dark-muted);">${escapeHtml(r.seating_pref)}</div>
            ${r.notes ? `<div style="font-size:0.74rem;color:var(--ink-earth);margin-top:2px;">&ldquo;${escapeHtml(r.notes)}&rdquo;</div>` : ''}
            ${r.admin_note ? `<div style="font-size:0.73rem;color:var(--sage);margin-top:2px;">Reply: ${escapeHtml(r.admin_note)}</div>` : ''}
          </td>
          <td>
            <div style="font-family:var(--font-mono);font-size:0.78rem;">${escapeHtml(r.guest_phone || r.contact)}</div>
            <div style="font-size:0.76rem;color:var(--ink-dark-muted);">${escapeHtml(r.guest_email || '')}</div>
          </td>
          <td style="font-family:var(--font-mono);">${escapeHtml(r.date_str)}</td>
          <td style="font-family:var(--font-mono);">${escapeHtml(r.time_str)}</td>
          <td style="font-family:var(--font-mono);">${r.party_size}</td>
          <td><span class="status-pill ${escapeHtml(r.status)}">${escapeHtml(r.status)}</span></td>
          <td><div class="actions-cluster">${actions.join('') || '<span style="font-size:0.75rem;color:var(--ink-dark-muted);">Closed</span>'}</div></td>
        </tr>
      `;
    })
    .join('');

  tbody.querySelectorAll('[data-res-action]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const id = Number(btn.dataset.resId);
      const nextStatus = btn.dataset.resAction;
      const resObj = state.reservations.find((x) => x.id === id);
      openReservationActionModal(resObj, nextStatus);
    });
  });
}

function openReservationActionModal(resObj, nextStatus) {
  const actionLabels = {
    confirmed: 'Confirm',
    waitlisted: 'Waitlist',
    rejected: 'Reject',
    cancelled: 'Cancel',
  };
  const actionWord = actionLabels[nextStatus] || 'Update';
  const notePlaceholder =
    nextStatus === 'waitlisted'
      ? 'Currently at capacity — you are #1 on our courtyard waitlist...'
      : 'Looking forward to hosting you in the garden courtyard...';

  openModal(`
    <div class="modal-head">
      <h3>${actionWord} Booking ${escapeHtml(resObj.reservation_code)}</h3>
      <button type="button" class="btn-close" id="modal-close">&times;</button>
    </div>
    <p style="font-size:0.9rem;color:var(--ink-dark-muted);margin-top:0;">
      <strong>${escapeHtml(resObj.guest_name)}</strong> &middot; ${escapeHtml(resObj.date_str)} at ${escapeHtml(resObj.time_str)} (${resObj.party_size} guests)
    </p>
    <form id="modal-res-form">
      <div class="field-group">
        <label for="mr-note">Note Shown on Live Tracker, Push &amp; Email (Optional)</label>
        <input class="field-input" id="mr-note" placeholder="${escapeHtml(notePlaceholder)}" />
      </div>
      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button type="button" class="btn-ghost-dark" id="m-btn-cancel">Back</button>
        <button type="submit" class="btn-primary">${actionWord} Reservation</button>
      </div>
      <div class="form-status" id="mr-status"></div>
    </form>
  `);
  document.getElementById('modal-close').addEventListener('click', closeModal);
  document.getElementById('m-btn-cancel').addEventListener('click', closeModal);
  document.getElementById('modal-res-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const result = await adminFetch(`/api/admin/reservations/${resObj.id}/status`, {
        method: 'PATCH',
        body: JSON.stringify({
          status: nextStatus,
          admin_note: document.getElementById('mr-note').value.trim(),
        }),
      });
      closeModal();
      await loadReservationsView();
      loadOverview();
      const parts = [`Reservation ${nextStatus}`, 'Live tracker updated'];
      if (result.email_result?.sent) parts.push('Email sent');
      else parts.push('SMTP email skipped');
      if ((result.push_result?.delivered || 0) > 0) {
        parts.push(`${result.push_result.delivered} browser push sent`);
      }
      showToast(parts.join(' · '));
    } catch (err) {
      document.getElementById('mr-status').className = 'form-status err';
      document.getElementById('mr-status').textContent = err.message;
    }
  });
}

let resDebounce = null;
document.getElementById('res-search').addEventListener('input', () => {
  clearTimeout(resDebounce);
  resDebounce = setTimeout(loadReservationsView, 220);
});
['res-filter-status', 'res-filter-date'].forEach((id) => {
  document.getElementById(id).addEventListener('change', loadReservationsView);
});
document.getElementById('btn-res-clear-filters').addEventListener('click', () => {
  document.getElementById('res-search').value = '';
  document.getElementById('res-filter-status').value = '';
  document.getElementById('res-filter-date').value = '';
  loadReservationsView();
});

// ---------------------------------------------------------------------------
// Admin Profile & Logout
// ---------------------------------------------------------------------------
function renderProfileView() {
  const a = state.admin;
  if (!a) return;
  document.getElementById('prof-name').value = a.name || '';
  document.getElementById('profile-summary').innerHTML = `
    <div><strong>Name:</strong> ${escapeHtml(a.name)}</div>
    <div><strong>Email:</strong> ${escapeHtml(a.email)}</div>
    <div><strong>Role:</strong> ${escapeHtml(a.role)}</div>
    <div><strong>Last Login:</strong> ${escapeHtml(a.last_login_at || 'Current session')}</div>
    <div><strong>Session Expires:</strong> ${escapeHtml(state.sessionExpires || '')}</div>
  `;
}

document.getElementById('profile-update-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const statusEl = document.getElementById('profile-status');
  statusEl.className = 'form-status';
  statusEl.textContent = 'Saving...';
  try {
    const res = await adminFetch('/api/admin/profile', {
      method: 'PUT',
      body: JSON.stringify({
        name: document.getElementById('prof-name').value.trim(),
        current_password: document.getElementById('prof-cur-pw').value,
        new_password: document.getElementById('prof-new-pw').value,
      }),
    });
    state.admin = res.admin;
    document.getElementById('topbar-admin-name').textContent = state.admin.name;
    document.getElementById('prof-cur-pw').value = '';
    document.getElementById('prof-new-pw').value = '';
    renderProfileView();
    statusEl.className = 'form-status ok';
    statusEl.textContent = 'Profile updated.';
    showToast('Admin profile updated');
  } catch (err) {
    statusEl.className = 'form-status err';
    statusEl.textContent = err.message;
  }
});

document.getElementById('btn-logout').addEventListener('click', async () => {
  try {
    await adminFetch('/api/admin/logout', { method: 'POST' });
  } catch (_err) {
    // Ignore errors during logout cleanup
  }
  redirectToLogin();
});

// ---------------------------------------------------------------------------
// Initial Session Verification Boot
// ---------------------------------------------------------------------------
async function initAdminDashboard() {
  try {
    const me = await adminFetch('/api/admin/me');
    if (me.csrf_token) sessionStorage.setItem(STORAGE_CSRF, me.csrf_token);
    state.admin = me.admin;
    state.sessionExpires = me.expires_at;

    document.getElementById('topbar-admin-name').textContent = state.admin.name;
    document.getElementById('auth-guard-screen').remove();
    document.getElementById('admin-layout').hidden = false;

    await loadOverview();
  } catch (_err) {
    redirectToLogin();
  }
}

initAdminDashboard();
