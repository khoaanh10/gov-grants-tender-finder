import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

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
} from '../src/grants.mjs';

const SAMPLE_OPPORTUNITIES = [
  {
    id: 'grants_gov:363268',
    source: 'grants_gov',
    sourceLabel: 'Grants.gov',
    opportunityNumber: '26-512',
    title: 'Unlocking Dataset Value for AI-Enabled Scientific Discovery',
    agency: 'U.S. National Science Foundation',
    organization: 'U.S. National Science Foundation',
    country: 'United States',
    region: 'North America',
    category: 'Artificial Intelligence',
    noticeType: 'Federal Grant',
    status: 'posted',
    amountUsd: 100000000,
    openDate: '2026-07-21',
    closeDate: '2027-11-03',
    cfdaOrProgram: '47.084, 47.049',
    recipientOrPi: null,
    abstract: 'Advancing scientific community datasets using artificial intelligence.',
    sourceUrl: 'https://www.grants.gov/search-results-detail/363268',
  },
  {
    id: 'nsf:2535322',
    source: 'nsf',
    sourceLabel: 'NSF Awards',
    opportunityNumber: '2535322',
    title: 'CAREER: Trustworthy Cyber-Physical Energy Systems',
    agency: 'NSF - Directorate for Computer and Information Science and Engineering',
    organization: 'Georgia Tech Research Corporation',
    country: 'United States',
    region: 'North America',
    category: 'Cybersecurity',
    noticeType: 'NSF R&D Award',
    status: 'active',
    amountUsd: 625000,
    openDate: '2026-03-01',
    closeDate: '2031-02-28',
    cfdaOrProgram: 'CFDA 47.070 | SaTC',
    recipientOrPi: 'Dr. Elena Alvarez',
    abstract: 'Formal verification and cybersecurity defenses for microgrid telemetry.',
    sourceUrl: 'https://www.nsf.gov/awardsearch/showAward?AWD_ID=2535322',
  },
  {
    id: 'nih:11124580',
    source: 'nih',
    sourceLabel: 'NIH RePORTER',
    opportunityNumber: '1R01CA301234-01',
    title: 'Multimodal Pathology AI for Oncology Risk Stratification',
    agency: 'NIH (NCI) - National Cancer Institute',
    organization: 'Fred Hutchinson Cancer Center',
    country: 'United States',
    region: 'North America',
    category: 'Health & Biotech',
    noticeType: 'NIH R&D Project',
    status: 'active',
    amountUsd: 1850000,
    openDate: '2026-05-15',
    closeDate: '2030-04-30',
    cfdaOrProgram: 'CFDA 93.394 | RP | PAR-24-112',
    recipientOrPi: 'Marcus Chen',
    abstract: 'Deep neural diagnostics for clinical histopathology imaging.',
    sourceUrl: 'https://reporter.nih.gov/project-details/11124580',
  },
  {
    id: 'worldbank:OP00487548',
    source: 'worldbank',
    sourceLabel: 'World Bank Tenders',
    opportunityNumber: 'RW-RISA-583924-GO-RFB',
    title: 'Digital Acceleration Project — PKI & Digital Identity Platform',
    agency: 'Rwanda Information Society Authority',
    organization: 'Republic of Rwanda',
    country: 'Rwanda',
    region: 'Eastern and Southern Africa',
    category: 'Global Procurement',
    noticeType: 'Invitation for Bids',
    status: 'Published',
    amountUsd: 100000000,
    openDate: '2026-12-16',
    closeDate: '2027-01-26',
    cfdaOrProgram: 'RFB - Request for Bids',
    recipientOrPi: null,
    abstract: 'Enterprise PKI system upgrade for national digital identity infrastructure.',
    sourceUrl: 'https://projects.worldbank.org/en/projects-operations/procurement-detail/OP00487548',
  },
  {
    id: 'grants_gov:358004',
    source: 'grants_gov',
    sourceLabel: 'Grants.gov',
    opportunityNumber: '25-531',
    title: 'Cybersecurity Innovation for Cyberinfrastructure (CICI)',
    agency: 'U.S. National Science Foundation',
    organization: 'U.S. National Science Foundation',
    country: 'United States',
    region: 'North America',
    category: 'Cybersecurity',
    noticeType: 'Federal Grant',
    status: 'posted',
    amountUsd: 1200000,
    openDate: '2025-01-04',
    closeDate: '2027-01-20',
    cfdaOrProgram: '47.075',
    recipientOrPi: null,
    abstract: 'Securing science workflows, telemetry, and federated compute infrastructure.',
    sourceUrl: 'https://www.grants.gov/search-results-detail/358004',
  },
];

test('getSourceMeta resolves all four official sources and handles unknowns', () => {
  assert.equal(getSourceMeta('grants_gov').label, 'Grants.gov');
  assert.equal(getSourceMeta('nsf').badge, 'NSF R&D');
  assert.equal(getSourceMeta('nih').tone, 'teal');
  assert.equal(getSourceMeta('worldbank').label, 'World Bank Tenders');
  assert.equal(getSourceMeta('unknown_feed').tone, 'neutral');
});

test('formatUsd and formatDateIso format values deterministically', () => {
  assert.equal(formatUsd(1250000), '$1,250,000');
  assert.equal(formatUsd(1250000, { compact: true }), '$1.25M');
  assert.equal(formatUsd(2500000000, { compact: true }), '$2.50B');
  assert.equal(formatUsd(625000, { compact: true }), '$625.0K');
  assert.equal(formatUsd(null), 'Unspecified');
  assert.equal(formatUsd(0), 'Unspecified');
  assert.equal(formatDateIso('2027-01-26T14:00:00Z'), '2027-01-26');
  assert.equal(formatDateIso(''), '—');
});

test('extractAgencies counts and orders agencies per source tab', () => {
  const all = extractAgencies(SAMPLE_OPPORTUNITIES, 'ALL');
  assert.equal(all[0].name, 'U.S. National Science Foundation');
  assert.equal(all[0].count, 2);

  const wbOnly = extractAgencies(SAMPLE_OPPORTUNITIES, 'worldbank');
  assert.equal(wbOnly.length, 1);
  assert.equal(wbOnly[0].name, 'Rwanda Information Society Authority');
});

test('filterOpportunities filters by source tab, search tokens, agency, min USD, and shortlist', () => {
  const bySource = filterOpportunities(SAMPLE_OPPORTUNITIES, { source: 'nih' });
  assert.equal(bySource.length, 1);
  assert.equal(bySource[0].id, 'nih:11124580');

  const byMultiToken = filterOpportunities(SAMPLE_OPPORTUNITIES, {
    search: 'rwanda pki',
  });
  assert.equal(byMultiToken.length, 1);
  assert.equal(byMultiToken[0].id, 'worldbank:OP00487548');

  const byAgency = filterOpportunities(SAMPLE_OPPORTUNITIES, {
    agency: 'U.S. National Science Foundation',
  });
  assert.equal(byAgency.length, 2);

  const byMinUsd = filterOpportunities(SAMPLE_OPPORTUNITIES, {
    minAmountUsd: 5000000,
  });
  assert.equal(byMinUsd.length, 2);

  const byShortlist = filterOpportunities(
    SAMPLE_OPPORTUNITIES,
    { shortlistOnly: true },
    new Set(['nsf:2535322', 'worldbank:OP00487548']),
  );
  assert.deepEqual(
    byShortlist.map((r) => r.id),
    ['nsf:2535322', 'worldbank:OP00487548'],
  );
});

test('sortOpportunities orders by amountDesc, closeDateAsc, and openDateDesc without mutating input', () => {
  const originalIds = SAMPLE_OPPORTUNITIES.map((x) => x.id);

  const byAmount = sortOpportunities(SAMPLE_OPPORTUNITIES, 'amountDesc');
  assert.equal(byAmount[0].amountUsd, 100000000);
  assert.equal(byAmount[byAmount.length - 1].amountUsd, 625000);

  const byDeadline = sortOpportunities(SAMPLE_OPPORTUNITIES, 'closeDateAsc');
  assert.equal(byDeadline[0].id, 'grants_gov:358004');
  assert.equal(byDeadline[1].id, 'worldbank:OP00487548');

  const byOpen = sortOpportunities(SAMPLE_OPPORTUNITIES, 'openDateDesc');
  assert.equal(byOpen[0].id, 'worldbank:OP00487548');

  assert.deepEqual(
    SAMPLE_OPPORTUNITIES.map((x) => x.id),
    originalIds,
  );
});

test('computeSummaryMetrics calculates accurate totals across sources and shortlist', () => {
  const metrics = computeSummaryMetrics(SAMPLE_OPPORTUNITIES, ['nih:11124580', 'nsf:2535322']);
  assert.equal(metrics.totalOpportunities, 5);
  assert.deepEqual(metrics.countsBySource, {
    grants_gov: 2,
    nsf: 1,
    nih: 1,
    worldbank: 1,
  });
  assert.equal(metrics.totalTrackableUsd, 203675000);
  assert.equal(metrics.agenciesCount, 4);
  assert.equal(metrics.countriesCount, 2);
  assert.equal(metrics.activeDeadlinesCount, 5);
  assert.equal(metrics.shortlistCount, 2);
  assert.equal(metrics.shortlistUsd, 2475000);
});

test('shortlist toggle and Web Storage helpers handle state safely', () => {
  let ids = toggleShortlistId([], 'nsf:2535322');
  assert.deepEqual(ids, ['nsf:2535322']);
  ids = toggleShortlistId(ids, 'nih:11124580');
  assert.deepEqual(ids, ['nsf:2535322', 'nih:11124580']);
  ids = toggleShortlistId(ids, 'nsf:2535322');
  assert.deepEqual(ids, ['nih:11124580']);

  const store = new Map();
  const mockStorage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, String(v)),
  };

  assert.equal(saveShortlistIds(mockStorage, ['grants_gov:363268', 'grants_gov:363268']), true);
  assert.deepEqual(loadShortlistIds(mockStorage), ['grants_gov:363268']);

  store.set(SHORTLIST_STORAGE_KEY, '{corrupt json');
  assert.deepEqual(loadShortlistIds(mockStorage), []);
});

test('opportunitiesToCsv escapes RFC-4180 quotes, commas, and spreadsheet formulas', () => {
  const custom = [
    {
      ...SAMPLE_OPPORTUNITIES[0],
      title: '=SUM(A1:A2) "AI, Robotics" Grant',
    },
  ];
  const csv = opportunitiesToCsv(custom, new Set(['grants_gov:363268']));
  const lines = csv.split('\r\n');
  assert.equal(lines.length, 2);
  assert.match(lines[0], /^ID,Source,Opportunity Number,Title,/);
  assert.match(lines[1], /"'=SUM\(A1:A2\) ""AI, Robotics"" Grant"/);
  assert.match(lines[1], /,YES,https:\/\/www\.grants\.gov\/search-results-detail\/363268$/);
});

test('real data/opportunities.json loads cleanly through JS filtering, metrics, and CSV export', async () => {
  const here = dirname(fileURLToPath(import.meta.url));
  const raw = await readFile(resolve(here, '../data/opportunities.json'), 'utf-8');
  const dataset = JSON.parse(raw);

  assert.equal(dataset.totalOpportunities, 100);
  const metrics = computeSummaryMetrics(dataset.opportunities, [dataset.opportunities[0].id]);
  assert.equal(metrics.totalOpportunities, 100);
  assert.equal(metrics.countsBySource.grants_gov, 30);
  assert.equal(metrics.countsBySource.nsf, 20);
  assert.equal(metrics.countsBySource.nih, 20);
  assert.equal(metrics.countsBySource.worldbank, 30);
  assert.equal(metrics.shortlistCount, 1);

  const agencies = extractAgencies(dataset.opportunities, 'ALL');
  assert.ok(agencies.length >= 20);

  const wbFiltered = filterOpportunities(dataset.opportunities, { source: 'worldbank' });
  assert.equal(wbFiltered.length, 30);

  const csv = opportunitiesToCsv(wbFiltered.slice(0, 5), [wbFiltered[0].id]);
  assert.equal(csv.split('\r\n').length, 6);
});
