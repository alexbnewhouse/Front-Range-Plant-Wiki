import test from 'node:test';
import assert from 'node:assert/strict';

import {
  computeFacetCounts,
  createDefaultState,
  getRelatedInGenus,
  matchesPlant,
  queryStringToState,
  sortPlants,
  stateToQueryString,
} from '../js/filter.js';

const SAMPLE_PLANTS = [
  {
    id: 'artemisia',
    row: 1,
    botanical: 'Artemisia',
    genus: 'Artemisia',
    common: 'sagebrush',
    category: 'Shrub',
    veryDry: 'Yes',
    groundCover: 'Yes',
    biennial: null,
    plantPortrait: true,
    isGenusOnly: true,
    coNative: 'Some spp.',
    winterInterest: 'Evergreen',
    invasive: null,
    bookPage: 43,
    heightMinIn: 12,
    heightMaxIn: 36,
    widthMinIn: 24,
    widthMaxIn: 48,
    nativeSpp: 'A. tridentata',
  },
  {
    id: 'centranthus-ruber',
    row: 2,
    botanical: 'Centranthus ruber',
    genus: 'Centranthus',
    common: 'red valerian',
    category: 'Perennial',
    veryDry: 'Yes',
    groundCover: null,
    biennial: null,
    plantPortrait: false,
    isGenusOnly: false,
    coNative: 'No',
    winterInterest: null,
    invasive: 'Aggressive',
    bookPage: 39,
    heightMinIn: 24,
    heightMaxIn: 36,
    widthMinIn: 18,
    widthMaxIn: 36,
  },
  {
    id: 'euphorbia-myrsinites',
    row: 3,
    botanical: 'Euphorbia myrsinites',
    genus: 'Euphorbia',
    common: 'myrtle spurge',
    category: 'Perennial',
    veryDry: null,
    groundCover: 'Yes',
    biennial: null,
    plantPortrait: false,
    isGenusOnly: false,
    coNative: 'No',
    winterInterest: 'Evergreen',
    invasive: 'CO List A',
    bookPage: 42,
    heightMinIn: 4,
    heightMaxIn: 8,
    widthMinIn: 12,
    widthMaxIn: 18,
  },
];

test('matchesPlant applies AND logic for traits and intersection counts in computeFacetCounts', () => {
  const s = createDefaultState();
  s.traits.add('D');
  s.traits.add('GC');

  const matched = SAMPLE_PLANTS.filter((p) => matchesPlant(p, s, new Set()));
  assert.deepEqual(
    matched.map((p) => p.id),
    ['artemisia']
  );

  const counts = computeFacetCounts(SAMPLE_PLANTS, s, new Set());
  assert.equal(counts.traits.D, 1);
  assert.equal(counts.traits.GC, 1);
  assert.equal(counts.traits.PP, 1);
  assert.equal(counts.traits.B, 0);
});

test('matchesPlant filters by hideNoxious, width buckets, and search (without _searchText)', () => {
  const s = createDefaultState();
  s.hideNoxious = true;
  assert.equal(
    SAMPLE_PLANTS.filter((p) => matchesPlant(p, s, new Set())).some((p) => p.id === 'euphorbia-myrsinites'),
    false
  );

  const sWidth = createDefaultState();
  sWidth.widths.add('3-6ft');
  assert.deepEqual(
    SAMPLE_PLANTS.filter((p) => matchesPlant(p, sWidth, new Set())).map((p) => p.id),
    ['artemisia']
  );

  const sSearch = createDefaultState();
  sSearch.search = 'tridentata';
  assert.deepEqual(
    SAMPLE_PLANTS.filter((p) => matchesPlant(p, sSearch, new Set())).map((p) => p.id),
    ['artemisia']
  );
});

test('sortPlants supports common-asc and width-asc/width-desc', () => {
  assert.deepEqual(
    sortPlants(SAMPLE_PLANTS, 'common-asc').map((p) => p.id),
    ['euphorbia-myrsinites', 'centranthus-ruber', 'artemisia']
  );
  assert.deepEqual(
    sortPlants(SAMPLE_PLANTS, 'width-asc').map((p) => p.id),
    ['euphorbia-myrsinites', 'centranthus-ruber', 'artemisia']
  );
  assert.deepEqual(
    sortPlants(SAMPLE_PLANTS, 'width-desc').map((p) => p.id),
    ['artemisia', 'centranthus-ruber', 'euphorbia-myrsinites']
  );
});

test('stateToQueryString and queryStringToState round-trip cleanly', () => {
  const s = createDefaultState();
  s.search = 'sage';
  s.categories.add('Shrub');
  s.widths.add('1-3ft');
  s.traits.add('D');
  s.traits.add('GC');
  s.hideNoxious = true;
  s.savedOnly = true;
  s.sort = 'width-asc';
  s.view = 'cards';

  const qs = stateToQueryString(s);
  const restored = queryStringToState(`?${qs}`);

  assert.equal(restored.search, 'sage');
  assert.deepEqual([...restored.categories], ['Shrub']);
  assert.deepEqual([...restored.widths], ['1-3ft']);
  assert.deepEqual([...restored.traits], ['D', 'GC']);
  assert.equal(restored.hideNoxious, true);
  assert.equal(restored.savedOnly, true);
  assert.equal(restored.sort, 'width-asc');
  assert.equal(restored.view, 'cards');
});

test('getRelatedInGenus excludes the active plant', () => {
  const plants = [
    { id: 'salvia-perennial', genus: 'Salvia', botanical: 'Salvia' },
    { id: 'salvia-annual-biennial', genus: 'Salvia', botanical: 'Salvia' },
    { id: 'salvia-aethiopis', genus: 'Salvia', botanical: 'Salvia aethiopis' },
  ];
  const rel = getRelatedInGenus(plants, plants[0]);
  assert.deepEqual(
    rel.map((p) => p.id),
    ['salvia-annual-biennial', 'salvia-aethiopis']
  );
});
