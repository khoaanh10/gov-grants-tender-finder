/**
 * Pure ES module for searching, filtering, sorting, shortlisting, analyzing,
 * and exporting non-dilutive US federal grants and World Bank procurement tenders.
 * Works identically in browser ES modules and Node.js (`node --test`).
 */

export const SOURCE_META = {
  grants_gov: {
    key: 'grants_gov',
    label: 'Grants.gov',
    shortLabel: 'Grants.gov',
    badge: 'FEDERAL GRANT',
    tone: 'emerald',
  },
  nsf: {
    key: 'nsf',
    label: 'NSF Awards',
    shortLabel: 'NSF',
    badge: 'NSF R&D',
    tone: 'sky',
  },
  nih: {
    key: 'nih',
    label: 'NIH RePORTER',
    shortLabel: 'NIH',
    badge: 'NIH BIOMED',
    tone: 'teal',
  },
  worldbank: {
    key: 'worldbank',
    label: 'World Bank Tenders',
    shortLabel: 'World Bank',
    badge: 'WB TENDER',
    tone: 'amber',
  },
};

export const SHORTLIST_STORAGE_KEY = 'gov_grants_tender_shortlist_v1';

/**
 * Return source display metadata.
 * @param {string} source
 */
export function getSourceMeta(source) {
  const key = String(source || '').trim().toLowerCase();
  return (
    SOURCE_META[key] || {
      key: key || 'unknown',
      label: key || 'Unknown Source',
      shortLabel: key || 'Other',
      badge: (key || 'OTHER').toUpperCase(),
      tone: 'neutral',
    }
  );
}

/**
 * Format a numeric USD value into readable currency (full or compact).
 * @param {number|null|undefined} amount
 * @param {{ compact?: boolean }} [options]
 */
export function formatUsd(amount, options = {}) {
  const num = Number(amount);
  if (amount === null || amount === undefined || !Number.isFinite(num) || num <= 0) {
    return 'Unspecified';
  }
  const { compact = false } = options;
  if (compact) {
    if (num >= 1e9) return `$${(num / 1e9).toFixed(2)}B`;
    if (num >= 1e6) return `$${(num / 1e6).toFixed(2)}M`;
    if (num >= 1e3) return `$${(num / 1e3).toFixed(1)}K`;
  }
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    maximumFractionDigits: 0,
  }).format(num);
}

/**
 * Format an ISO-8601 date string cleanly for UI display.
 * @param {string|null|undefined} value
 */
export function formatDateIso(value) {
  const raw = String(value || '').trim();
  if (!raw) return '—';
  return raw.slice(0, 10);
}

/**
 * Extract sorted unique agency names (optionally scoped by source tab).
 * @param {Array<Record<string, any>>} opportunities
 * @param {string} [source='ALL']
 */
export function extractAgencies(opportunities, source = 'ALL') {
  const list = Array.isArray(opportunities) ? opportunities : [];
  const sourceFilter = String(source || 'ALL').trim().toLowerCase();
  const counts = new Map();

  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    if (sourceFilter !== 'all' && String(item.source || '').toLowerCase() !== sourceFilter) {
      continue;
    }
    const agency = String(item.agency || '').trim();
    if (!agency) continue;
    counts.set(agency, (counts.get(agency) || 0) + 1);
  }

  return Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([name, count]) => ({ name, count }));
}

/**
 * Normalize a shortlist collection into a Set of string IDs.
 * @param {Set<string>|Array<string>|null|undefined} shortlistIds
 * @returns {Set<string>}
 */
function toShortlistSet(shortlistIds) {
  if (shortlistIds instanceof Set) {
    return shortlistIds;
  }
  if (Array.isArray(shortlistIds)) {
    return new Set(shortlistIds.map((id) => String(id)));
  }
  return new Set();
}

/**
 * Filter opportunities across source tab, keyword search, agency, minimum USD, and shortlist toggle.
 * @param {Array<Record<string, any>>} opportunities
 * @param {Record<string, any>} [filters]
 * @param {Set<string>|Array<string>} [shortlistIds]
 */
export function filterOpportunities(opportunities, filters = {}, shortlistIds = []) {
  const list = Array.isArray(opportunities) ? opportunities : [];
  const source = String(filters.source || 'ALL').trim().toLowerCase();
  const agency = String(filters.agency || 'ALL').trim();
  const search = String(filters.search || '').trim().toLowerCase();
  const minAmountUsd = Number(filters.minAmountUsd || 0);
  const shortlistOnly = Boolean(filters.shortlistOnly);
  const savedSet = toShortlistSet(shortlistIds);
  const searchTokens = search ? search.split(/\s+/).filter(Boolean) : [];

  return list.filter((item) => {
    if (!item || typeof item !== 'object') return false;

    if (source && source !== 'all') {
      if (String(item.source || '').trim().toLowerCase() !== source) {
        return false;
      }
    }

    if (agency && agency.toUpperCase() !== 'ALL') {
      if (String(item.agency || '').trim() !== agency) {
        return false;
      }
    }

    if (minAmountUsd > 0) {
      const amount = Number(item.amountUsd || 0);
      if (!Number.isFinite(amount) || amount < minAmountUsd) {
        return false;
      }
    }

    if (shortlistOnly) {
      if (!savedSet.has(String(item.id || ''))) {
        return false;
      }
    }

    if (searchTokens.length > 0) {
      const haystack = [
        item.title,
        item.agency,
        item.organization,
        item.opportunityNumber,
        item.country,
        item.region,
        item.category,
        item.cfdaOrProgram,
        item.noticeType,
        item.recipientOrPi,
        item.abstract,
        item.sourceLabel,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();

      for (const token of searchTokens) {
        if (!haystack.includes(token)) {
          return false;
        }
      }
    }

    return true;
  });
}

/**
 * Sort opportunities by selected comparator without mutating the input array.
 * @param {Array<Record<string, any>>} opportunities
 * @param {string} [sortBy='amountDesc']
 */
export function sortOpportunities(opportunities, sortBy = 'amountDesc') {
  const list = Array.isArray(opportunities) ? [...opportunities] : [];
  const mode = String(sortBy || 'amountDesc');

  const numVal = (v) => {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 ? n : 0;
  };

  const dateVal = (v, fallback) => {
    const s = String(v || '').trim();
    return /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(0, 10) : fallback;
  };

  list.sort((a, b) => {
    if (mode === 'amountDesc') {
      const diff = numVal(b.amountUsd) - numVal(a.amountUsd);
      if (diff !== 0) return diff;
      return dateVal(b.openDate, '0000-00-00').localeCompare(dateVal(a.openDate, '0000-00-00'));
    }
    if (mode === 'openDateDesc') {
      const diff = dateVal(b.openDate, '0000-00-00').localeCompare(dateVal(a.openDate, '0000-00-00'));
      if (diff !== 0) return diff;
      return numVal(b.amountUsd) - numVal(a.amountUsd);
    }
    if (mode === 'closeDateAsc') {
      const diff = dateVal(a.closeDate, '9999-12-31').localeCompare(dateVal(b.closeDate, '9999-12-31'));
      if (diff !== 0) return diff;
      return numVal(b.amountUsd) - numVal(a.amountUsd);
    }
    if (mode === 'titleAsc') {
      return String(a.title || '').localeCompare(String(b.title || ''));
    }
    // default 'featured': keep funded & fresh opportunities sorted cleanly
    const diff = dateVal(b.openDate, '0000-00-00').localeCompare(dateVal(a.openDate, '0000-00-00'));
    if (diff !== 0) return diff;
    return numVal(b.amountUsd) - numVal(a.amountUsd);
  });

  return list;
}

/**
 * Compute aggregate dashboard KPIs across opportunities and saved shortlist IDs.
 * @param {Array<Record<string, any>>} opportunities
 * @param {Set<string>|Array<string>} [shortlistIds]
 */
export function computeSummaryMetrics(opportunities, shortlistIds = []) {
  const list = Array.isArray(opportunities) ? opportunities : [];
  const savedSet = toShortlistSet(shortlistIds);
  const countsBySource = {
    grants_gov: 0,
    nsf: 0,
    nih: 0,
    worldbank: 0,
  };
  const agencies = new Set();
  const countries = new Set();

  let totalTrackableUsd = 0;
  let fundedCount = 0;
  let activeDeadlinesCount = 0;
  let shortlistUsd = 0;
  let shortlistCount = 0;

  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    const src = String(item.source || '').toLowerCase();
    if (Object.prototype.hasOwnProperty.call(countsBySource, src)) {
      countsBySource[src] += 1;
    }
    if (item.agency) agencies.add(String(item.agency).trim());
    if (item.country) countries.add(String(item.country).trim());

    const amt = Number(item.amountUsd || 0);
    if (Number.isFinite(amt) && amt > 0) {
      totalTrackableUsd += amt;
      fundedCount += 1;
    }

    if (item.closeDate && /^\d{4}-\d{2}-\d{2}/.test(String(item.closeDate))) {
      activeDeadlinesCount += 1;
    }

    if (savedSet.has(String(item.id || ''))) {
      shortlistCount += 1;
      if (Number.isFinite(amt) && amt > 0) {
        shortlistUsd += amt;
      }
    }
  }

  return {
    totalOpportunities: list.length,
    countsBySource,
    totalTrackableUsd,
    fundedCount,
    avgAwardUsd: fundedCount > 0 ? totalTrackableUsd / fundedCount : 0,
    agenciesCount: agencies.size,
    countriesCount: countries.size,
    activeDeadlinesCount,
    shortlistCount,
    shortlistUsd,
  };
}

/**
 * Pure toggle helper returning a new deduplicated array of shortlisted opportunity IDs.
 * @param {Array<string>|Set<string>} currentIds
 * @param {string} targetId
 * @returns {Array<string>}
 */
export function toggleShortlistId(currentIds, targetId) {
  const id = String(targetId || '').trim();
  const next = new Set(Array.isArray(currentIds) ? currentIds.map(String) : Array.from(currentIds || [], String));
  if (!id) return Array.from(next);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  return Array.from(next);
}

/**
 * Safely load shortlisted IDs from a Web Storage-compatible object.
 * @param {{ getItem?: (k: string) => string|null }|null|undefined} storage
 * @param {string} [storageKey=SHORTLIST_STORAGE_KEY]
 * @returns {Array<string>}
 */
export function loadShortlistIds(storage, storageKey = SHORTLIST_STORAGE_KEY) {
  if (!storage || typeof storage.getItem !== 'function') return [];
  try {
    const raw = storage.getItem(storageKey);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return Array.from(new Set(parsed.map((v) => String(v).trim()).filter(Boolean)));
  } catch {
    return [];
  }
}

/**
 * Safely persist shortlisted IDs into a Web Storage-compatible object.
 * @param {{ setItem?: (k: string, v: string) => void }|null|undefined} storage
 * @param {Array<string>|Set<string>} ids
 * @param {string} [storageKey=SHORTLIST_STORAGE_KEY]
 */
export function saveShortlistIds(storage, ids, storageKey = SHORTLIST_STORAGE_KEY) {
  if (!storage || typeof storage.setItem !== 'function') return false;
  try {
    const clean = Array.from(new Set(Array.from(ids || [], (v) => String(v).trim()).filter(Boolean)));
    storage.setItem(storageKey, JSON.stringify(clean));
    return true;
  } catch {
    return false;
  }
}

/**
 * Escape a cell safely for RFC-4180 CSV output.
 * @param {unknown} value
 */
function csvCell(value) {
  const raw = value === null || value === undefined ? '' : String(value);
  const needsFormulaGuard = /^[=+\-@]/.test(raw);
  const safe = needsFormulaGuard ? `'${raw}` : raw;
  if (/[",\r\n]/.test(safe)) {
    return `"${safe.replace(/"/g, '""')}"`;
  }
  return safe;
}

/**
 * Export opportunities to RFC-4180 CSV string with Shortlisted flag.
 * @param {Array<Record<string, any>>} opportunities
 * @param {Set<string>|Array<string>} [shortlistIds=[]]
 * @returns {string}
 */
export function opportunitiesToCsv(opportunities, shortlistIds = []) {
  const list = Array.isArray(opportunities) ? opportunities : [];
  const savedSet = toShortlistSet(shortlistIds);
  const headers = [
    'ID',
    'Source',
    'Opportunity Number',
    'Title',
    'Agency',
    'Organization / Recipient',
    'Country',
    'Category',
    'Notice Type',
    'Status',
    'Amount USD',
    'Open Date',
    'Close / Deadline Date',
    'CFDA / Program',
    'Shortlisted',
    'Official URL',
  ];

  const rows = [headers.map(csvCell).join(',')];
  for (const item of list) {
    if (!item || typeof item !== 'object') continue;
    const isSaved = savedSet.has(String(item.id || ''));
    rows.push(
      [
        item.id,
        item.sourceLabel || getSourceMeta(item.source).label,
        item.opportunityNumber,
        item.title,
        item.agency,
        item.organization || item.recipientOrPi || '',
        item.country || '',
        item.category || '',
        item.noticeType || '',
        item.status || '',
        item.amountUsd ?? '',
        item.openDate || '',
        item.closeDate || '',
        item.cfdaOrProgram || '',
        isSaved ? 'YES' : 'NO',
        item.sourceUrl || '',
      ]
        .map(csvCell)
        .join(','),
    );
  }
  return rows.join('\r\n');
}
