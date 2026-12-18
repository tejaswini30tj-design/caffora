/**
 * Realistic 3D Page-Turning Menu Book Controller
 * - Pure GPU CSS 3D transitions (zero scroll-event frame lag!)
 * - Dynamically renders categories, dishes, uploaded food photos, availability,
 *   and featured highlights directly from the backend database
 * - Supports live search and dietary filtering across book spreads
 */

import { formatINR, resolveImageUrl } from './config.js';

function clamp(v, min = 0, max = 1) {
  return Math.max(min, Math.min(max, v));
}

function escapeHtml(str) {
  return String(str ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

export function createMenuBook() {
  const headingTitle = document.getElementById('book-heading-title');
  const shadowPlate = document.getElementById('book-shadow-plate');
  const spreadEl = document.getElementById('book-spread');
  const chapterTabsEl = document.getElementById('chapter-tabs');
  const progressLabel = document.getElementById('book-progress-label');
  const btnPrev = document.getElementById('btn-book-prev');
  const btnNext = document.getElementById('btn-book-next');
  const dietPills = Array.from(document.querySelectorAll('.diet-pill'));
  const searchInput = document.getElementById('menu-search-input');

  let currentMenu = null;
  let leavesData = [];
  let leafElements = [];
  let chapterTargetMap = [];
  let currentSpread = 0; // 0 = closed cover; 1..numLeaves = open spreads
  let activeDiet = 'all';
  let searchQuery = '';

  function itemMatchesFilters(item) {
    const hay = `${item.name || ''} ${item.badge || ''} ${item.brew_spec || ''} ${
      item.description || ''
    }`.toLowerCase();
    const dietOk = activeDiet === 'all' || hay.includes(activeDiet);
    const searchOk = !searchQuery || hay.includes(searchQuery);
    return dietOk && searchOk;
  }

  function buildItemRowHtml(item) {
    const imgSrc = resolveImageUrl(item.image_url);
    const photoHtml = imgSrc
      ? `<img src="${escapeHtml(imgSrc)}" alt="${escapeHtml(
          item.name
        )}" class="menu-row-photo" loading="lazy" onerror="this.style.display='none'" />`
      : '';

    const featuredBadge = item.featured
      ? `<span class="menu-badge is-featured">Chef&rsquo;s Feature</span>`
      : '';
    const soldOutBadge = !item.available
      ? `<span class="menu-badge is-sold-out">Sold Out</span>`
      : '';
    const badgeHtml = item.badge
      ? `<span class="menu-badge">${escapeHtml(item.badge)}</span>`
      : '';
    const specHtml = item.brew_spec
      ? `<span class="menu-spec">${escapeHtml(item.brew_spec)}</span>`
      : '';

    const dimmedClass = itemMatchesFilters(item) ? '' : 'is-dimmed';
    const soldOutClass = item.available ? '' : 'is-sold-out';

    return `
      <article class="menu-row ${dimmedClass} ${soldOutClass}" data-item-text="${escapeHtml(
        `${item.name || ''} ${item.badge || ''} ${item.brew_spec || ''} ${
          item.description || ''
        }`.toLowerCase()
      )}">
        ${photoHtml}
        <div class="menu-row-body">
          <div class="menu-row-top">
            <span class="menu-item-name">${escapeHtml(item.name)}</span>
            <span class="menu-leader" aria-hidden="true"></span>
            <span class="menu-item-price">${formatINR(item.price)}</span>
          </div>
          ${item.description ? `<p class="menu-row-desc">${escapeHtml(item.description)}</p>` : ''}
          <div class="menu-row-meta">${featuredBadge}${soldOutBadge}${badgeHtml}${specHtml}</div>
        </div>
      </article>
    `;
  }

  function renderPageHtml(page) {
    if (page.type === 'cover') {
      const meta = page.meta;
      return `
        <div class="cover-face leaf-face">
          <div class="cover-frame">
            <div class="cover-edition">${escapeHtml(meta.edition_label)}</div>
            <div class="cover-center">
              <div class="cover-emblem" aria-hidden="true">
                <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                  <path d="M4 11h16a8 8 0 0 1-16 0Z" />
                  <path d="M8 7c1.5-2 4.5-2 6 0" />
                  <path d="M12 4.5c1-1.5 2.5-2 4-1.5" />
                </svg>
              </div>
              <h3 class="cover-title">${escapeHtml(meta.book_title)}</h3>
              <p class="cover-subtitle">${escapeHtml(meta.book_subtitle)}</p>
            </div>
            <div class="cover-footer">
              <span>Bengaluru &middot; Karnataka</span>
              <span>Open Menu &rarr;</span>
            </div>
          </div>
        </div>
      `;
    }

    if (page.type === 'toc') {
      const meta = page.meta;
      const tocRows = page.chapters
        .map(
          (ch, idx) => `
          <button type="button" class="toc-link" data-jump-spread="${ch.spreadIndex}">
            <span class="toc-link-title">${String(idx + 1).padStart(2, '0')}. ${escapeHtml(ch.name)}</span>
            <span class="toc-link-count">${ch.itemCount} ${ch.itemCount === 1 ? 'dish' : 'dishes'}</span>
          </button>
        `
        )
        .join('');

      return `
        <div class="paper-face leaf-face">
          <div class="page-head">
            <span class="page-chapter">Preface &amp; Index</span>
            <span class="page-folio">i</span>
          </div>
          <h3 class="page-title">${escapeHtml(meta.book_title)}</h3>
          <p class="toc-note">&ldquo;${escapeHtml(meta.cover_note)}&rdquo;</p>
          <div class="toc-list">${tocRows}</div>
        </div>
      `;
    }

    if (page.type === 'category') {
      const rowsHtml = page.items.length
        ? page.items.map(buildItemRowHtml).join('')
        : `<p style="font-size:0.84rem;color:var(--ink-dark-muted);margin-top:16px;">Seasonal additions coming soon to this chapter.</p>`;
      return `
        <div class="paper-face leaf-face">
          <div class="page-head">
            <span class="page-chapter">${escapeHtml(page.chapterLabel)}</span>
            <span class="page-folio">${String(page.folio).padStart(2, '0')}</span>
          </div>
          <h3 class="page-title">${escapeHtml(page.title)}</h3>
          <p class="page-subtitle">${escapeHtml(page.subtitle)}</p>
          <div class="menu-list">${rowsHtml}</div>
        </div>
      `;
    }

    return `
      <div class="paper-face leaf-face">
        <div class="page-head">
          <span class="page-chapter">Kitchen Standards</span>
          <span class="page-folio">${String(page.folio).padStart(2, '0')}</span>
        </div>
        <div class="back-notes">
          <div>
            <h3 class="page-title">Sourced Across Karnataka</h3>
            <p class="page-subtitle">Prepared fresh daily at 742, 12th Main, Indiranagar</p>
            <div class="back-box">
              <h4>Dietary &amp; Allergen Care</h4>
              <p>
                Every nourish bowl and specialty espresso can be crafted 100% vegan using
                house-pressed oat milk or roasted almond milk. All gluten-free ragi, buckwheat,
                and almond-meal bakes are prepared on dedicated wheat-free trays.
              </p>
              <div class="dietary-legend">
                <span class="menu-badge">Zero Refined Sugar</span>
                <span class="menu-badge">100% Estate Arabica</span>
                <span class="menu-badge">Local Millets</span>
              </div>
            </div>
          </div>
          <div class="page-folio" style="border-top:1px solid var(--paper-rule);padding-top:12px;">
            All prices in INR &middot; Ask our baristas about daily single-origin Chikmagalur pour-overs.
          </div>
        </div>
      </div>
    `;
  }

  function paginateMenu(menu) {
    const isMobile = window.innerWidth <= 780;
    const itemsPerPage = isMobile ? 3 : 4;
    const contentPages = [];
    const chaptersMeta = [];

    (menu.categories || []).forEach((cat, idx) => {
      const items = cat.items || [];
      const chunks = [];
      for (let i = 0; i < items.length; i += itemsPerPage) {
        chunks.push(items.slice(i, i + itemsPerPage));
      }
      if (!chunks.length) chunks.push([]);

      const chapterStartIndex = contentPages.length;
      chunks.forEach((chunk, chunkIdx) => {
        contentPages.push({
          type: 'category',
          chapterId: cat.id,
          chapterLabel: `Chapter ${String(idx + 1).padStart(2, '0')}${
            chunks.length > 1 ? ` · Part ${chunkIdx + 1}` : ''
          }`,
          title: cat.name,
          subtitle: cat.subtitle || '',
          items: chunk,
          folio: contentPages.length + 1,
        });
      });

      chaptersMeta.push({
        id: cat.id,
        name: cat.name,
        itemCount: items.length,
        contentPageIndex: chapterStartIndex,
      });
    });

    contentPages.push({
      type: 'notes',
      folio: contentPages.length + 1,
    });

    if (isMobile) {
      chapterTargetMap = chaptersMeta.map((c) => ({
        name: c.name,
        spreadIndex: 2 + c.contentPageIndex,
      }));
      const allPages = [
        { type: 'cover', meta: menu.meta },
        {
          type: 'toc',
          meta: menu.meta,
          chapters: chapterTargetMap.map((c, idx) => ({
            ...c,
            itemCount: chaptersMeta[idx].itemCount,
          })),
        },
        ...contentPages,
      ];
      return {
        isMobile: true,
        leaves: allPages.slice(0, -1).map((p) => ({ front: p, back: null })),
        rightBasePage: allPages[allPages.length - 1],
      };
    }

    if (contentPages.length % 2 === 0) {
      contentPages.splice(contentPages.length - 1, 0, {
        type: 'notes',
        folio: contentPages.length,
      });
      contentPages[contentPages.length - 1].folio = contentPages.length;
    }

    chapterTargetMap = chaptersMeta.map((c) => ({
      name: c.name,
      spreadIndex: Math.floor((c.contentPageIndex + 1) / 2) + 1,
      itemCount: c.itemCount,
    }));

    const tocPage = {
      type: 'toc',
      meta: menu.meta,
      chapters: chapterTargetMap,
    };

    const leaves = [
      { front: { type: 'cover', meta: menu.meta }, back: tocPage, isCover: true },
    ];
    for (let j = 0; j < contentPages.length - 1; j += 2) {
      leaves.push({
        front: contentPages[j],
        back: contentPages[j + 1],
        isCover: false,
      });
    }

    return {
      isMobile: false,
      leaves,
      rightBasePage: contentPages[contentPages.length - 1],
    };
  }

  function applySpreadState(prevSpread) {
    const numLeaves = leavesData.length;
    const isMobile = window.innerWidth <= 780;

    if (!isMobile) {
      shadowPlate.style.transform = currentSpread === 0 ? 'translateX(-25%)' : 'translateX(0%)';
    } else {
      shadowPlate.style.transform = 'none';
    }

    const leftBoard = document.getElementById('book-board-left');
    const leftStack = document.getElementById('paper-stack-left');
    if (leftBoard && leftStack) {
      const open = currentSpread > 0;
      leftBoard.classList.toggle('visible', open);
      leftStack.classList.toggle('visible', open);
    }

    const deltaDir = currentSpread >= prevSpread ? 1 : -1;

    leafElements.forEach((leafEl, idx) => {
      const shouldBeFlipped = idx < currentSpread;
      const wasFlipped = leafEl.classList.contains('is-flipped');

      leafEl.classList.toggle('is-next-turn', idx === currentSpread);
      leafEl.classList.toggle('is-prev-turn', idx === currentSpread - 1);

      if (shouldBeFlipped !== wasFlipped) {
        const orderPos = deltaDir > 0 ? idx - prevSpread : prevSpread - 1 - idx;
        const delayMs = Math.max(0, orderPos) * 75;
        leafEl.style.transitionDelay = `${delayMs}ms`;
        leafEl.classList.toggle('is-flipped', shouldBeFlipped);
        leafEl.classList.add('is-turning');
        leafEl.style.zIndex = String(numLeaves + 20 - Math.max(0, orderPos));
        setTimeout(() => {
          leafEl.classList.remove('is-turning');
          leafEl.style.transitionDelay = '0ms';
          leafEl.style.zIndex = shouldBeFlipped
            ? String(idx + 1)
            : String(numLeaves - idx);
        }, 560 + delayMs);
      } else {
        leafEl.style.transitionDelay = '0ms';
        leafEl.classList.toggle('is-flipped', shouldBeFlipped);
        leafEl.style.zIndex = shouldBeFlipped
          ? String(idx + 1)
          : String(numLeaves - idx);
      }
    });

    progressLabel.textContent =
      currentSpread === 0 ? 'Cover' : `Spread ${currentSpread} / ${numLeaves}`;
    btnPrev.disabled = currentSpread <= 0;
    btnNext.disabled = currentSpread >= numLeaves;

    let activeTabSpread = 0;
    chapterTargetMap.forEach((c) => {
      if (currentSpread >= c.spreadIndex) {
        activeTabSpread = c.spreadIndex;
      }
    });
    chapterTabsEl.querySelectorAll('.chapter-pill').forEach((pill) => {
      pill.classList.toggle('active', Number(pill.dataset.jumpSpread) === activeTabSpread);
    });
  }

  function goToSpread(targetIdx) {
    const numLeaves = leavesData.length;
    const next = clamp(targetIdx, 0, numLeaves);
    if (next === currentSpread) return;
    const prev = currentSpread;
    currentSpread = next;
    applySpreadState(prev);
  }

  function applyLiveFilters() {
    let firstMatchSpread = null;

    spreadEl.querySelectorAll('.menu-row').forEach((row) => {
      const text = row.dataset.itemText || '';
      const dietOk = activeDiet === 'all' || text.includes(activeDiet);
      const searchOk = !searchQuery || text.includes(searchQuery);
      const match = dietOk && searchOk;
      row.classList.toggle('is-dimmed', !match);

      if (match && firstMatchSpread === null && (activeDiet !== 'all' || searchQuery)) {
        const leaf = row.closest('[data-leaf-index]');
        if (leaf) {
          const leafIdx = Number(leaf.dataset.leafIndex);
          const isBack = Boolean(row.closest('.leaf-back'));
          firstMatchSpread = isBack ? leafIdx + 1 : leafIdx;
        }
      }
    });

    if ((activeDiet !== 'all' || searchQuery) && currentSpread === 0) {
      goToSpread(firstMatchSpread || 1);
    } else if (searchQuery && firstMatchSpread !== null) {
      goToSpread(firstMatchSpread);
    }
  }

  function renderBook(menu) {
    currentMenu = menu;
    headingTitle.textContent = menu.meta.book_title;

    const layout = paginateMenu(menu);
    leavesData = layout.leaves;
    currentSpread = clamp(currentSpread, 0, leavesData.length);

    let html = '';
    if (!layout.isMobile) {
      html += `
        <div class="book-board book-board-left" id="book-board-left"></div>
        <div class="book-board book-board-right"></div>
        <div class="paper-stack-left" id="paper-stack-left"></div>
        <div class="paper-stack-right"></div>
        <div class="book-leaf" style="z-index: 0; cursor: default;">
          ${renderPageHtml(layout.rightBasePage)}
        </div>
      `;
    } else {
      html += `
        <div class="book-leaf" style="z-index: 0; cursor: default;">
          ${renderPageHtml(layout.rightBasePage)}
        </div>
      `;
    }

    leavesData.forEach((leaf, idx) => {
      const frontHtml = renderPageHtml(leaf.front);
      const backHtml = leaf.back ? renderPageHtml(leaf.back) : '';
      html += `
        <div class="book-leaf ${leaf.isCover ? 'is-cover-leaf' : ''}" data-leaf-index="${idx}">
          <div class="leaf-front leaf-face">${frontHtml}</div>
          ${backHtml ? `<div class="leaf-back leaf-face">${backHtml}</div>` : ''}
        </div>
      `;
    });

    spreadEl.innerHTML = html;
    leafElements = Array.from(spreadEl.querySelectorAll('.book-leaf[data-leaf-index]'));

    chapterTabsEl.innerHTML = `
      <button type="button" class="chapter-pill active" data-jump-spread="0">Cover</button>
      ${chapterTargetMap
        .map(
          (ch) =>
            `<button type="button" class="chapter-pill" data-jump-spread="${ch.spreadIndex}">${escapeHtml(
              ch.name
            )}</button>`
        )
        .join('')}
    `;

    spreadEl.querySelectorAll('[data-jump-spread]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        goToSpread(Number(btn.dataset.jumpSpread));
      });
    });

    chapterTabsEl.querySelectorAll('[data-jump-spread]').forEach((btn) => {
      btn.addEventListener('click', () => {
        goToSpread(Number(btn.dataset.jumpSpread));
      });
    });

    leafElements.forEach((leafEl, idx) => {
      leafEl.addEventListener('click', (e) => {
        if (e.target.closest('button')) return;
        const target = idx < currentSpread ? idx : idx + 1;
        goToSpread(target);
      });
    });

    applySpreadState(currentSpread);
  }

  dietPills.forEach((pill) => {
    pill.addEventListener('click', () => {
      activeDiet = pill.dataset.diet;
      dietPills.forEach((p) => p.classList.toggle('active', p === pill));
      applyLiveFilters();
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', () => {
      searchQuery = searchInput.value.trim().toLowerCase();
      applyLiveFilters();
    });
  }

  btnPrev.addEventListener('click', () => goToSpread(currentSpread - 1));
  btnNext.addEventListener('click', () => goToSpread(currentSpread + 1));

  window.addEventListener('resize', () => {
    if (currentMenu) renderBook(currentMenu);
  });

  return {
    render: renderBook,
    goToSpread,
  };
}
