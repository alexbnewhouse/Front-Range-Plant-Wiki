/**
 * Pure filtering, sorting, facet counting, and genus-relation helpers
 * for The Undaunted Garden plant database.
 */

const NOXIOUS_STATUSES = new Set([
  'CO List A',
  'CO List B',
  'CO List C',
  'Federal noxious weed',
]);

const CO_NATIVE_ORDER = {
  Yes: 0,
  'Some spp.': 1,
  Borderline: 2,
  No: 3,
};

const INVASIVE_ORDER = {
  'CO List A': 0,
  'CO List B': 1,
  'CO List C': 2,
  'Federal noxious weed': 3,
  'CO Watch List': 4,
  Aggressive: 5,
  'Some spp. aggressive': 6,
  'Genus has listed spp.': 7,
};

const TRAIT_MATCHERS = {
  D: (p) => p.veryDry !== null && p.veryDry !== undefined && p.veryDry !== '',
  GC: (p) => p.groundCover !== null && p.groundCover !== undefined && p.groundCover !== '',
  B: (p) => p.biennial !== null && p.biennial !== undefined && p.biennial !== '',
  PP: (p) => p.plantPortrait === true,
  genusOnly: (p) => p.isGenusOnly === true,
};

// Buckets are half-open ranges [lo, hi) in inches; a plant matches if its size range overlaps.
const rangeBucket = (minKey, maxKey, lo, hi) => (p) =>
  p[minKey] != null && p[maxKey] != null && p[minKey] < hi && p[maxKey] > lo;

const BUCKET_BOUNDS = [
  ['under-1ft', 0, 12],
  ['1-3ft', 12, 36],
  ['3-6ft', 36, 72],
  ['6-15ft', 72, 180],
  ['15ft-plus', 180, Infinity],
];

const SIZE_MATCHERS = Object.fromEntries(
  BUCKET_BOUNDS.map(([key, lo, hi]) => [key, rangeBucket('heightMinIn', 'heightMaxIn', lo, hi)])
);

const WIDTH_MATCHERS = Object.fromEntries(
  BUCKET_BOUNDS.map(([key, lo, hi]) => [key, rangeBucket('widthMinIn', 'widthMaxIn', lo, hi)])
);

/**
 * Creates a fresh default filter/view state object.
 * @returns {object}
 */
export function createDefaultState() {
  return {
    search: '',
    categories: new Set(),
    coNative: new Set(),
    traits: new Set(),
    sizes: new Set(),
    widths: new Set(),
    winter: new Set(),
    invasive: new Set(),
    pages: new Set(),
    hideNoxious: false,
    savedOnly: false,
    sort: 'botanical-asc',
    view: 'table',
  };
}

/**
 * Checks whether a plant matches any selected option in a matcher-based facet.
 * @param {object} plant
 * @param {Set<string>|undefined} selectedSet
 * @param {Record<string, (p: object) => boolean>} matchers
 * @returns {boolean}
 */
function matchesMultiFacet(plant, selectedSet, matchers) {
  if (!selectedSet || selectedSet.size === 0) {
    return true;
  }
  for (const key of selectedSet) {
    const matcher = matchers[key];
    if (matcher && matcher(plant)) {
      return true;
    }
  }
  return false;
}

/**
 * Checks whether a plant matches all selected options in a matcher-based facet (AND logic).
 * @param {object} plant
 * @param {Set<string>|undefined} selectedSet
 * @param {Record<string, (p: object) => boolean>} matchers
 * @returns {boolean}
 */
function matchesAllFacets(plant, selectedSet, matchers) {
  if (!selectedSet || selectedSet.size === 0) {
    return true;
  }
  for (const key of selectedSet) {
    const matcher = matchers[key];
    if (!matcher || !matcher(plant)) {
      return false;
    }
  }
  return true;
}

/**
 * Checks whether a single plant matches all active filters in `state`.
 * @param {object} plant
 * @param {object} state
 * @param {Set<string|number>} savedIds
 * @returns {boolean}
 */
export function matchesPlant(plant, state, savedIds) {
  if (state.savedOnly && (!savedIds || !savedIds.has(plant.id))) {
    return false;
  }

  if (state.hideNoxious && plant.invasive && NOXIOUS_STATUSES.has(plant.invasive)) {
    return false;
  }

  if (state.categories.size > 0 && !state.categories.has(plant.category)) {
    return false;
  }

  if (state.coNative.size > 0 && !state.coNative.has(plant.coNative)) {
    return false;
  }

  if (state.winter.size > 0 && !state.winter.has(plant.winterInterest ?? 'None')) {
    return false;
  }

  if (state.invasive.size > 0 && !state.invasive.has(plant.invasive ?? 'None')) {
    return false;
  }

  if (state.pages.size > 0 && !state.pages.has(String(plant.bookPage ?? ''))) {
    return false;
  }

  if (!matchesAllFacets(plant, state.traits, TRAIT_MATCHERS)) {
    return false;
  }

  if (!matchesMultiFacet(plant, state.sizes, SIZE_MATCHERS)) {
    return false;
  }

  if (!matchesMultiFacet(plant, state.widths, WIDTH_MATCHERS)) {
    return false;
  }

  const query = state.search ? state.search.trim().toLowerCase() : '';
  if (query) {
    const haystack =
      plant._searchText ??
      [
        plant.botanical,
        plant.common,
        plant.statusNotes,
        plant.bookNotes,
        plant.category,
        plant.genus,
        plant.nativeSpp,
        plant.nonNativeSpp,
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();

    if (!haystack.includes(query)) {
      return false;
    }
  }

  return true;
}

/**
 * Compares two botanical names case-insensitively.
 * @param {object} a
 * @param {object} b
 * @returns {number}
 */
function compareBotanical(a, b) {
  return (a.botanical || '').localeCompare(b.botanical || '', undefined, {
    sensitivity: 'base',
  });
}

/**
 * Returns a new sorted array of plants according to `sortKey`.
 * @param {Array<object>} plants
 * @param {string} sortKey
 * @returns {Array<object>}
 */
export function sortPlants(plants, sortKey) {
  const copy = [...plants];

  switch (sortKey) {
    case 'botanical-desc':
      return copy.sort((a, b) => compareBotanical(b, a));

    case 'common-asc':
      return copy.sort((a, b) => {
        const ca = a.common || '';
        const cb = b.common || '';
        if (!ca && !cb) return compareBotanical(a, b);
        if (!ca) return 1;
        if (!cb) return -1;
        const cmp = ca.localeCompare(cb, undefined, { sensitivity: 'base' });
        return cmp !== 0 ? cmp : compareBotanical(a, b);
      });

    case 'common-desc':
      return copy.sort((a, b) => {
        const ca = a.common || '';
        const cb = b.common || '';
        if (!ca && !cb) return compareBotanical(a, b);
        if (!ca) return 1;
        if (!cb) return -1;
        const cmp = cb.localeCompare(ca, undefined, { sensitivity: 'base' });
        return cmp !== 0 ? cmp : compareBotanical(a, b);
      });

    case 'category':
      return copy.sort((a, b) => {
        const cmp = (a.category || '').localeCompare(b.category || '');
        return cmp !== 0 ? cmp : compareBotanical(a, b);
      });

    case 'co-native':
      return copy.sort((a, b) => {
        const rankA = CO_NATIVE_ORDER[a.coNative] ?? 99;
        const rankB = CO_NATIVE_ORDER[b.coNative] ?? 99;
        return rankA !== rankB ? rankA - rankB : compareBotanical(a, b);
      });

    case 'invasive':
      return copy.sort((a, b) => {
        const rankA = INVASIVE_ORDER[a.invasive] ?? 99;
        const rankB = INVASIVE_ORDER[b.invasive] ?? 99;
        return rankA !== rankB ? rankA - rankB : compareBotanical(a, b);
      });

    case 'page':
      return copy.sort((a, b) => {
        const pageA = a.bookPage != null ? Number(a.bookPage) : Infinity;
        const pageB = b.bookPage != null ? Number(b.bookPage) : Infinity;
        if (pageA !== pageB) {
          return pageA - pageB;
        }
        if (a.row !== b.row) {
          return (a.row ?? 0) - (b.row ?? 0);
        }
        return compareBotanical(a, b);
      });

    case 'height-asc':
      return copy.sort((a, b) => {
        const minA = a.heightMinIn != null ? Number(a.heightMinIn) : Infinity;
        const minB = b.heightMinIn != null ? Number(b.heightMinIn) : Infinity;
        if (minA !== minB) {
          return minA - minB;
        }
        const maxA = a.heightMaxIn != null ? Number(a.heightMaxIn) : Infinity;
        const maxB = b.heightMaxIn != null ? Number(b.heightMaxIn) : Infinity;
        return maxA !== maxB ? maxA - maxB : compareBotanical(a, b);
      });

    case 'height-desc':
      return copy.sort((a, b) => {
        const maxA = a.heightMaxIn != null ? Number(a.heightMaxIn) : -Infinity;
        const maxB = b.heightMaxIn != null ? Number(b.heightMaxIn) : -Infinity;
        if (maxA !== maxB) {
          return maxB - maxA;
        }
        const minA = a.heightMinIn != null ? Number(a.heightMinIn) : -Infinity;
        const minB = b.heightMinIn != null ? Number(b.heightMinIn) : -Infinity;
        return minB !== minA ? minB - minA : compareBotanical(a, b);
      });

    case 'width-asc':
      return copy.sort((a, b) => {
        const minA = a.widthMinIn != null ? Number(a.widthMinIn) : Infinity;
        const minB = b.widthMinIn != null ? Number(b.widthMinIn) : Infinity;
        if (minA !== minB) {
          return minA - minB;
        }
        const maxA = a.widthMaxIn != null ? Number(a.widthMaxIn) : Infinity;
        const maxB = b.widthMaxIn != null ? Number(b.widthMaxIn) : Infinity;
        return maxA !== maxB ? maxA - maxB : compareBotanical(a, b);
      });

    case 'width-desc':
      return copy.sort((a, b) => {
        const maxA = a.widthMaxIn != null ? Number(a.widthMaxIn) : -Infinity;
        const maxB = b.widthMaxIn != null ? Number(b.widthMaxIn) : -Infinity;
        if (maxA !== maxB) {
          return maxB - maxA;
        }
        const minA = a.widthMinIn != null ? Number(a.widthMinIn) : -Infinity;
        const minB = b.widthMinIn != null ? Number(b.widthMinIn) : -Infinity;
        return minB !== minA ? minB - minA : compareBotanical(a, b);
      });

    case 'spreadsheet':
      return copy.sort((a, b) => (a.row ?? 0) - (b.row ?? 0));

    case 'botanical-asc':
    default:
      return copy.sort(compareBotanical);
  }
}

/**
 * Tallies counts for a single-value field across plants matching all other filters.
 * @param {Array<object>} allPlants
 * @param {object} state
 * @param {Set<string|number>} savedIds
 * @param {string} facetKey
 * @param {(plant: object) => string|null|undefined} getValue
 * @returns {Record<string, number>}
 */
function countSingleValueFacet(allPlants, state, savedIds, facetKey, getValue) {
  const relaxed = { ...state, [facetKey]: new Set() };
  const counts = {};

  for (const plant of allPlants) {
    if (!matchesPlant(plant, relaxed, savedIds)) {
      continue;
    }
    const val = getValue(plant);
    if (val !== null && val !== undefined && val !== '') {
      const key = String(val);
      counts[key] = (counts[key] || 0) + 1;
    }
  }

  return counts;
}

/**
 * Tallies counts for a multi-matcher facet across plants matching all other filters.
 * @param {Array<object>} allPlants
 * @param {object} state
 * @param {Set<string|number>} savedIds
 * @param {string} facetKey
 * @param {Record<string, (p: object) => boolean>} matchers
 * @returns {Record<string, number>}
 */
function countMultiMatcherFacet(allPlants, state, savedIds, facetKey, matchers) {
  const relaxed = { ...state, [facetKey]: new Set() };
  const counts = Object.fromEntries(Object.keys(matchers).map((k) => [k, 0]));

  for (const plant of allPlants) {
    if (!matchesPlant(plant, relaxed, savedIds)) {
      continue;
    }
    for (const [key, matcher] of Object.entries(matchers)) {
      if (matcher(plant)) {
        counts[key] += 1;
      }
    }
  }

  return counts;
}

/**
 * Tallies intersection counts for an AND-combined facet across plants matching the full state.
 * @param {Array<object>} allPlants
 * @param {object} state
 * @param {Set<string|number>} savedIds
 * @param {Record<string, (p: object) => boolean>} matchers
 * @returns {Record<string, number>}
 */
function countAndFacet(allPlants, state, savedIds, matchers) {
  const counts = Object.fromEntries(Object.keys(matchers).map((k) => [k, 0]));

  for (const plant of allPlants) {
    if (!matchesPlant(plant, state, savedIds)) {
      continue;
    }
    for (const [key, matcher] of Object.entries(matchers)) {
      if (matcher(plant)) {
        counts[key] += 1;
      }
    }
  }

  return counts;
}

/**
 * Computes option counts for every facet, relaxing OR facets' own selection
 * while using intersection counts for AND facets (`traits`).
 * @param {Array<object>} allPlants
 * @param {object} state
 * @param {Set<string|number>} savedIds
 * @returns {object}
 */
export function computeFacetCounts(allPlants, state, savedIds) {
  return {
    categories: countSingleValueFacet(allPlants, state, savedIds, 'categories', (p) => p.category),
    coNative: countSingleValueFacet(allPlants, state, savedIds, 'coNative', (p) => p.coNative),
    traits: countAndFacet(allPlants, state, savedIds, TRAIT_MATCHERS),
    sizes: countMultiMatcherFacet(allPlants, state, savedIds, 'sizes', SIZE_MATCHERS),
    widths: countMultiMatcherFacet(allPlants, state, savedIds, 'widths', WIDTH_MATCHERS),
    winter: countSingleValueFacet(allPlants, state, savedIds, 'winter', (p) => p.winterInterest),
    invasive: countSingleValueFacet(allPlants, state, savedIds, 'invasive', (p) => p.invasive),
    pages: countSingleValueFacet(allPlants, state, savedIds, 'pages', (p) => p.bookPage),
  };
}

const QUERY_SET_KEYS = [
  ['cat', 'categories'],
  ['size', 'sizes'],
  ['width', 'widths'],
  ['native', 'coNative'],
  ['trait', 'traits'],
  ['winter', 'winter'],
  ['invasive', 'invasive'],
  ['page', 'pages'],
];

/**
 * Serializes non-default filter, sort, and view fields into a URL query string (without leading `?`).
 * @param {object} state
 * @returns {string}
 */
export function stateToQueryString(state) {
  const params = new URLSearchParams();
  if (state.search && state.search.trim()) {
    params.set('q', state.search.trim());
  }
  for (const [paramKey, stateKey] of QUERY_SET_KEYS) {
    if (state[stateKey] instanceof Set && state[stateKey].size > 0) {
      params.set(paramKey, [...state[stateKey]].join(','));
    }
  }
  if (state.hideNoxious) {
    params.set('hideNoxious', '1');
  }
  if (state.savedOnly) {
    params.set('saved', '1');
  }
  if (state.sort && state.sort !== 'botanical-asc') {
    params.set('sort', state.sort);
  }
  if (state.view && state.view !== 'table') {
    params.set('view', state.view);
  }
  return params.toString();
}

/**
 * Hydrates a fresh state object from a URL search string (`?q=...` or `q=...`).
 * @param {string} searchStr
 * @returns {object}
 */
export function queryStringToState(searchStr) {
  const state = createDefaultState();
  if (!searchStr) {
    return state;
  }
  const params = new URLSearchParams(searchStr.startsWith('?') ? searchStr.slice(1) : searchStr);
  const q = params.get('q');
  if (q) {
    state.search = q;
  }
  for (const [paramKey, stateKey] of QUERY_SET_KEYS) {
    const raw = params.get(paramKey);
    if (raw) {
      for (const item of raw.split(',')) {
        const trimmed = item.trim();
        if (trimmed) {
          state[stateKey].add(trimmed);
        }
      }
    }
  }
  if (params.get('hideNoxious') === '1') {
    state.hideNoxious = true;
  }
  if (params.get('saved') === '1') {
    state.savedOnly = true;
  }
  const sort = params.get('sort');
  if (sort) {
    state.sort = sort;
  }
  const view = params.get('view');
  if (view === 'cards' || view === 'table') {
    state.view = view;
  }
  return state;
}

/**
 * Returns other plant entries sharing the same genus as `plant`, sorted alphabetically.
 * @param {Array<object>} allPlants
 * @param {object} plant
 * @returns {Array<object>}
 */
export function getRelatedInGenus(allPlants, plant) {
  if (!plant || !plant.genus) {
    return [];
  }
  return allPlants
    .filter((other) => other.genus === plant.genus && other.id !== plant.id)
    .sort(compareBotanical);
}
