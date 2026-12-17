import {
  SHORTLIST_STORAGE_KEY,
  computeSummaryMetrics,
  extractAgencies,
  filterOpportunities,
  formatDateIso,
  formatUsd,
  getSourceMeta,
  loadShortlistIds,
  opportunitiesToCsv,
  saveShortlistIds,
  sortOpportunities,
  toggleShortlistId,
} from './src/grants.mjs';

const state = {
  dataset: null,
  opportunities: [],
  filtered: [],
  shortlistIds: [],
  filters: {
    source: 'ALL',
    search: '',
    agency: 'ALL',
    minAmountUsd: 0,
    shortlistOnly: false,
  },
  sortBy: 'amountDesc',
};

const els = {
  statusText: document.getElementById('live-status-text'),
  heroMetaCaption: document.getElementById('hero-meta-caption'),
  kpiTotal: document.getElementById('kpi-total-opps'),
  kpiTotalMeta: document.getElementById('kpi-total-meta'),
  kpiVolume: document.getElementById('kpi-trackable-usd'),
  kpiVolumeMeta: document.getElementById('kpi-volume-meta'),
  kpiAgencies: document.getElementById('kpi-agencies'),
  kpiAgenciesMeta: document.getElementById('kpi-agencies-meta'),
  kpiDeadlines: document.getElementById('kpi-deadlines'),
  kpiDeadlinesMeta: document.getElementById('kpi-deadlines-meta'),
  kpiShortlist: document.getElementById('kpi-shortlist'),
  kpiShortlistMeta: document.getElementById('kpi-shortlist-meta'),
  sourceTabs: Array.from(document.querySelectorAll('[data-source]')),
  searchInput: document.getElementById('filter-search'),
  agencySelect: document.getElementById('filter-agency'),
  minAmountSelect: document.getElementById('filter-min-amount'),
  sortSelect: document.getElementById('filter-sort'),
  shortlistOnlyBtn: document.getElementById('toggle-shortlist-only'),
  shortlistBadgeCount: document.getElementById('shortlist-btn-count'),
  resetBtn: document.getElementById('reset-filters-btn'),
  exportFilteredBtn: document.getElementById('export-filtered-csv-btn'),
  exportShortlistBtn: document.getElementById('export-shortlist-csv-btn'),
  toolbarSummary: document.getElementById('toolbar-summary'),
  grid: document.getElementById('opportunities-grid'),
  explorerBadge: document.getElementById('explorer-live-badge'),
};

function createEl(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function formatUtcTimestamp(isoStr) {
  if (!isoStr) return 'Recently synced';
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return String(isoStr);
  return `${dt.toISOString().replace('T', ' ').slice(0, 16)} UTC`;
}

function getSafeStorage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function downloadCsvFile(csvText, filename) {
  const blob = new Blob([csvText], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', filename);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function updateSourceTabCounts(countsBySource, total) {
  for (const btn of els.sourceTabs) {
    const sourceKey = btn.dataset.source || 'ALL';
    const isActive = sourceKey.toUpperCase() === state.filters.source.toUpperCase() ||
      sourceKey.toLowerCase() === state.filters.source.toLowerCase();
    btn.classList.toggle('active', isActive);
    btn.setAttribute('aria-selected', isActive ? 'true' : 'false');

    const countEl = btn.querySelector('.tab-count');
    if (countEl) {
      const val =
        sourceKey === 'ALL'
          ? total
          : countsBySource[sourceKey] ?? 0;
      countEl.textContent = String(val);
    }
  }
}

function populateAgencyFilter() {
  if (!els.agencySelect) return;
  const agencies = extractAgencies(state.opportunities, state.filters.source);
  const prevValue = state.filters.agency;
  const hasPrev = prevValue === 'ALL' || agencies.some((a) => a.name === prevValue);
  if (!hasPrev) {
    state.filters.agency = 'ALL';
  }

  els.agencySelect.replaceChildren();
  const allOpt = createEl('option', '', `All Agencies (${agencies.length})`);
  allOpt.value = 'ALL';
  els.agencySelect.appendChild(allOpt);

  for (const item of agencies) {
    const opt = createEl('option', '', `${item.name} (${item.count})`);
    opt.value = item.name;
    els.agencySelect.appendChild(opt);
  }
  els.agencySelect.value = state.filters.agency;
}

function renderTopMetrics() {
  const metrics = computeSummaryMetrics(state.opportunities, state.shortlistIds);
  const updatedStr = formatUtcTimestamp(state.dataset?.updatedAtUtc);

  if (els.statusText) {
    els.statusText.textContent = `LIVE SOVEREIGN FUNDING FEED · UPDATED ${updatedStr} · ${metrics.totalOpportunities} OPPORTUNITIES`;
  }
  if (els.heroMetaCaption) {
    els.heroMetaCaption.textContent = `${metrics.countsBySource.grants_gov} Grants.gov · ${metrics.countsBySource.nsf} NSF · ${metrics.countsBySource.nih} NIH · ${metrics.countsBySource.worldbank} World Bank`;
  }
  if (els.explorerBadge) {
    els.explorerBadge.textContent = `SYNCED ${updatedStr}`;
  }

  if (els.kpiTotal) els.kpiTotal.textContent = String(metrics.totalOpportunities);
  if (els.kpiTotalMeta) {
    els.kpiTotalMeta.textContent = `${metrics.countsBySource.grants_gov} federal grants · ${metrics.countsBySource.worldbank} World Bank notices`;
  }

  if (els.kpiVolume) els.kpiVolume.textContent = formatUsd(metrics.totalTrackableUsd, { compact: true });
  if (els.kpiVolumeMeta) {
    els.kpiVolumeMeta.textContent = `Across ${metrics.fundedCount} funded awards & project commitments`;
  }

  if (els.kpiAgencies) els.kpiAgencies.textContent = String(metrics.agenciesCount);
  if (els.kpiAgenciesMeta) {
    els.kpiAgenciesMeta.textContent = `${metrics.countriesCount} countries & sovereign authorities`;
  }

  if (els.kpiDeadlines) els.kpiDeadlines.textContent = String(metrics.activeDeadlinesCount);
  if (els.kpiDeadlinesMeta) {
    els.kpiDeadlinesMeta.textContent = 'Records with close, expiration, or bid deadlines';
  }

  if (els.kpiShortlist) els.kpiShortlist.textContent = String(metrics.shortlistCount);
  if (els.kpiShortlistMeta) {
    els.kpiShortlistMeta.textContent =
      metrics.shortlistCount > 0
        ? `${formatUsd(metrics.shortlistUsd, { compact: true })} combined saved value`
        : 'Saved in browser localStorage';
  }

  if (els.shortlistBadgeCount) {
    els.shortlistBadgeCount.textContent = String(metrics.shortlistCount);
  }
  if (els.shortlistOnlyBtn) {
    els.shortlistOnlyBtn.setAttribute('aria-pressed', state.filters.shortlistOnly ? 'true' : 'false');
  }
  if (els.exportShortlistBtn) {
    els.exportShortlistBtn.disabled = metrics.shortlistCount === 0;
    els.exportShortlistBtn.textContent = `Export Shortlist CSV (${metrics.shortlistCount})`;
  }

  updateSourceTabCounts(metrics.countsBySource, metrics.totalOpportunities);
}

function buildMetaItem(label, value, valueClass = '') {
  const wrap = createEl('div', 'opp-meta-item');
  wrap.appendChild(createEl('span', 'opp-meta-label', label));
  const valEl = createEl('span', `opp-meta-val ${valueClass}`.trim(), value || '—');
  valEl.title = String(value || '');
  wrap.appendChild(valEl);
  return wrap;
}

function handleToggleBookmark(oppId) {
  state.shortlistIds = toggleShortlistId(state.shortlistIds, oppId);
  saveShortlistIds(getSafeStorage(), state.shortlistIds, SHORTLIST_STORAGE_KEY);
  renderTopMetrics();
  refreshResults();
}

function renderOpportunities() {
  if (!els.grid) return;
  els.grid.replaceChildren();

  const savedSet = new Set(state.shortlistIds);

  if (els.toolbarSummary) {
    const scopeLabel =
      state.filters.source === 'ALL'
        ? 'all 4 official feeds'
        : getSourceMeta(state.filters.source).label;
    els.toolbarSummary.textContent = `Showing ${state.filtered.length} of ${state.opportunities.length} live opportunities (${scopeLabel}) · ${state.shortlistIds.length} saved in shortlist`;
  }

  if (state.filtered.length === 0) {
    const empty = createEl('div', 'empty-state');
    empty.appendChild(createEl('h3', '', 'No opportunities match the current filters'));
    empty.appendChild(
      createEl(
        'p',
        '',
        'Clear your keyword query, switch back to All Sources, or disable the Shortlist-Only toggle to inspect all live records.',
      ),
    );
    els.grid.appendChild(empty);
    return;
  }

  const fragment = document.createDocumentFragment();
  for (const opp of state.filtered) {
    const meta = getSourceMeta(opp.source);
    const isSaved = savedSet.has(opp.id);

    const card = createEl('article', `opp-card${isSaved ? ' shortlisted' : ''}`);

    const top = createEl('div', 'opp-card-top');
    const badges = createEl('div', 'badge-row');
    badges.appendChild(createEl('span', `badge ${meta.tone}`, meta.badge));
    if (opp.category) {
      badges.appendChild(createEl('span', 'badge', opp.category));
    }
    if (opp.noticeType && opp.noticeType !== meta.label) {
      badges.appendChild(createEl('span', 'badge', opp.noticeType));
    }
    top.appendChild(badges);

    const bookmarkBtn = createEl(
      'button',
      'bookmark-btn',
      isSaved ? '★ Saved' : '☆ Save',
    );
    bookmarkBtn.type = 'button';
    bookmarkBtn.setAttribute('aria-pressed', isSaved ? 'true' : 'false');
    bookmarkBtn.setAttribute('aria-label', `${isSaved ? 'Remove' : 'Save'} ${opp.title} to shortlist`);
    bookmarkBtn.addEventListener('click', () => handleToggleBookmark(opp.id));
    top.appendChild(bookmarkBtn);
    card.appendChild(top);

    card.appendChild(createEl('h3', 'opp-title', opp.title));

    const metaGrid = createEl('div', 'opp-meta-grid');
    metaGrid.appendChild(buildMetaItem('Agency / Authority', opp.agency));
    metaGrid.appendChild(
      buildMetaItem(
        opp.source === 'worldbank' ? 'Project Commitment' : 'Award / Ceiling USD',
        formatUsd(opp.amountUsd),
        opp.amountUsd ? 'amount' : '',
      ),
    );
    metaGrid.appendChild(
      buildMetaItem(
        opp.source === 'worldbank' ? 'Country / Region' : 'Recipient / Org',
        opp.source === 'worldbank'
          ? `${opp.country || 'International'}${opp.region ? ` · ${opp.region}` : ''}`
          : opp.organization || opp.recipientOrPi || opp.agency,
      ),
    );
    const dateRange = `${formatDateIso(opp.openDate)} → ${formatDateIso(opp.closeDate)}`;
    metaGrid.appendChild(buildMetaItem('Posted / Deadline', dateRange));
    card.appendChild(metaGrid);

    card.appendChild(createEl('p', 'opp-abstract', opp.abstract));

    const footer = createEl('div', 'opp-card-footer');
    const idLabel = opp.cfdaOrProgram
      ? `${opp.opportunityNumber} · ${opp.cfdaOrProgram}`
      : opp.opportunityNumber;
    footer.appendChild(createEl('span', 'opp-id-pill', idLabel));

    const extLink = createEl('a', 'opp-link', 'Official Notice ↗');
    extLink.href = opp.sourceUrl || '#';
    extLink.target = '_blank';
    extLink.rel = 'noopener noreferrer';
    footer.appendChild(extLink);
    card.appendChild(footer);

    fragment.appendChild(card);
  }

  els.grid.appendChild(fragment);
}

function refreshResults() {
  const filtered = filterOpportunities(
    state.opportunities,
    state.filters,
    state.shortlistIds,
  );
  state.filtered = sortOpportunities(filtered, state.sortBy);
  renderOpportunities();
}

function bindEvents() {
  for (const btn of els.sourceTabs) {
    btn.addEventListener('click', () => {
      state.filters.source = btn.dataset.source || 'ALL';
      populateAgencyFilter();
      renderTopMetrics();
      refreshResults();
    });
  }

  els.searchInput?.addEventListener('input', (e) => {
    state.filters.search = e.target.value || '';
    refreshResults();
  });

  els.agencySelect?.addEventListener('change', (e) => {
    state.filters.agency = e.target.value || 'ALL';
    refreshResults();
  });

  els.minAmountSelect?.addEventListener('change', (e) => {
    state.filters.minAmountUsd = Number(e.target.value || 0);
    refreshResults();
  });

  els.sortSelect?.addEventListener('change', (e) => {
    state.sortBy = e.target.value || 'amountDesc';
    refreshResults();
  });

  els.shortlistOnlyBtn?.addEventListener('click', () => {
    state.filters.shortlistOnly = !state.filters.shortlistOnly;
    renderTopMetrics();
    refreshResults();
  });

  els.resetBtn?.addEventListener('click', () => {
    state.filters = {
      source: 'ALL',
      search: '',
      agency: 'ALL',
      minAmountUsd: 0,
      shortlistOnly: false,
    };
    state.sortBy = 'amountDesc';
    if (els.searchInput) els.searchInput.value = '';
    if (els.minAmountSelect) els.minAmountSelect.value = '0';
    if (els.sortSelect) els.sortSelect.value = 'amountDesc';
    populateAgencyFilter();
    renderTopMetrics();
    refreshResults();
  });

  els.exportFilteredBtn?.addEventListener('click', () => {
    const csv = opportunitiesToCsv(state.filtered, state.shortlistIds);
    const stamp = new Date().toISOString().slice(0, 10);
    downloadCsvFile(csv, `gov-grants-tenders-filtered-${stamp}.csv`);
  });

  els.exportShortlistBtn?.addEventListener('click', () => {
    const savedSet = new Set(state.shortlistIds);
    const savedItems = state.opportunities.filter((item) => savedSet.has(item.id));
    if (savedItems.length === 0) return;
    const csv = opportunitiesToCsv(savedItems, state.shortlistIds);
    const stamp = new Date().toISOString().slice(0, 10);
    downloadCsvFile(csv, `gov-grants-tenders-shortlist-${stamp}.csv`);
  });
}

async function init() {
  state.shortlistIds = loadShortlistIds(getSafeStorage(), SHORTLIST_STORAGE_KEY);
  bindEvents();

  try {
    const res = await fetch('./data/opportunities.json', { cache: 'no-store' });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status} loading opportunities.json`);
    }
    const data = await res.json();
    state.dataset = data;
    state.opportunities = Array.isArray(data?.opportunities) ? data.opportunities : [];
    populateAgencyFilter();
    renderTopMetrics();
    refreshResults();
  } catch (err) {
    if (els.statusText) {
      els.statusText.textContent = 'UNABLE TO LOAD LIVE DATASET';
    }
    if (els.grid) {
      els.grid.replaceChildren(
        createEl(
          'div',
          'empty-state',
          `Failed to load data/opportunities.json: ${err?.message || err}`,
        ),
      );
    }
  }
}

init();
