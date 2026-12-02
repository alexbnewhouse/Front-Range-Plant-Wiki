/**
 * Formatting, escaping, severity classification, and CSV export helpers
 * for The Undaunted Garden plant database.
 */

const HTML_ESCAPE_MAP = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
};

const INVASIVE_SEVERITY_MAP = {
  'CO List A': 'list-a',
  'CO List B': 'list-bc',
  'CO List C': 'list-bc',
  'CO Watch List': 'watch',
  'Federal noxious weed': 'watch',
  'Aggressive': 'aggressive',
  'Some spp. aggressive': 'aggressive',
  'Genus has listed spp.': 'aggressive',
};

const CSV_COLUMNS = [
  { header: 'Botanical name', get: (p) => p.botanical },
  { header: 'Common name', get: (p) => p.common },
  { header: 'Category', get: (p) => p.category },
  { header: 'Very dry (D)', get: (p) => p.veryDry },
  { header: 'Ground cover (GC)', get: (p) => p.groundCover },
  { header: 'Biennial (B)', get: (p) => p.biennial },
  {
    header: 'Plant portrait (PP)',
    get: (p) => (p.plantPortrait === true ? 'Yes' : p.plantPortrait || ''),
  },
  { header: 'CO native', get: (p) => p.coNative },
  { header: 'Evergreen / winter interest', get: (p) => p.winterInterest },
  { header: 'Invasive / aggressive', get: (p) => p.invasive },
  { header: 'Status notes', get: (p) => p.statusNotes },
  { header: 'Book notes', get: (p) => p.bookNotes },
  { header: 'Book page', get: (p) => p.bookPage },
  { header: 'Mature height', get: (p) => p.matureHeight },
  { header: 'Mature width', get: (p) => p.matureWidth },
  { header: 'Size notes', get: (p) => p.sizeNote },
  { header: 'CO native species', get: (p) => p.nativeSpp },
  { header: 'Non-native species', get: (p) => p.nonNativeSpp },
];

const NON_ITALIC_RANKS = new Set(['var.', 'subsp.', 'ssp.', 'f.', 'cv.', 'spp.', 'sp.']);

/**
 * Escapes HTML special characters so untrusted strings render safely as text.
 * @param {unknown} str
 * @returns {string}
 */
export function escapeHtml(str) {
  if (str === null || str === undefined) {
    return '';
  }
  return String(str).replace(/[&<>"']/g, (ch) => HTML_ESCAPE_MAP[ch]);
}

/**
 * Formats a botanical segment (without `(aka ...)` annotations) using `<i>` tags
 * for Latin genus/species words while keeping cultivars, ranks, and `×` unitalicized.
 * @param {string} segment
 * @returns {string}
 */
function formatBotanicalSegment(segment) {
  const tokens = segment.match(/'[^']*'|\s+|,|[^\s,']+/g);
  if (!tokens) {
    return '';
  }

  let html = '';
  let latinRun = [];

  const flushLatinRun = () => {
    if (latinRun.length === 0) {
      return;
    }
    html += `<i>${escapeHtml(latinRun.join(' '))}</i>`;
    latinRun = [];
  };

  for (let i = 0; i < tokens.length; i += 1) {
    const token = tokens[i];

    if (/^\s+$/.test(token)) {
      if (latinRun.length === 0) {
        html += token;
      }
      continue;
    }

    if (token === ',' || token.startsWith("'")) {
      flushLatinRun();
      // Preserve single space before a cultivar quote if preceded by Latin text
      if (token.startsWith("'") && html && !html.endsWith(' ')) {
        html += ' ';
      }
      if (token.startsWith("'") && token.endsWith("'") && token.length >= 2) {
        html += `'${escapeHtml(token.slice(1, -1))}'`;
      } else {
        html += escapeHtml(token);
      }
      continue;
    }

    if (token === 'x' || token === '×') {
      flushLatinRun();
      if (html && !html.endsWith(' ')) {
        html += ' ';
      }
      html += '×';
      continue;
    }

    if (NON_ITALIC_RANKS.has(token.toLowerCase())) {
      flushLatinRun();
      if (html && !html.endsWith(' ')) {
        html += ' ';
      }
      html += escapeHtml(token);
      continue;
    }

    // Latin word (genus, species, epithet, or abbreviated genus like "R.")
    if (latinRun.length === 0 && html && !html.endsWith(' ') && !html.endsWith(',')) {
      html += ' ';
    }
    latinRun.push(token);
  }

  flushLatinRun();
  return html;
}

/**
 * Formats a botanical name with `<i>` tags for Latin names, styled `(aka ...)`
 * annotations, `×` for hybrids, and unitalicized cultivar quotes and ranks.
 * @param {string|null|undefined} name
 * @returns {string}
 */
export function formatBotanicalHtml(name) {
  if (!name) {
    return '';
  }

  const trimmed = String(name).trim();
  const akaMatch = trimmed.match(/^(.*?)\s*\(aka\s+([^)]+)\)(.*)$/i);
  if (!akaMatch) {
    return formatBotanicalSegment(trimmed);
  }

  const [, mainPart, akaPart, trailing] = akaMatch;
  const mainHtml = formatBotanicalSegment(mainPart.trim());
  const akaHtml = formatBotanicalSegment(akaPart.trim());
  const trailingHtml = trailing ? formatBotanicalSegment(trailing) : '';

  return `${mainHtml} <span class="aka">(aka ${akaHtml})</span>${trailingHtml}`;
}

/**
 * Maps an invasive/aggressive status string to a severity key for styling.
 * @param {string|null|undefined} invasive
 * @returns {'list-a'|'list-bc'|'watch'|'aggressive'|null}
 */
export function getInvasiveSeverity(invasive) {
  if (!invasive) {
    return null;
  }
  return INVASIVE_SEVERITY_MAP[invasive] || null;
}

/**
 * Escapes a single value according to RFC-4180 CSV rules.
 * @param {unknown} value
 * @returns {string}
 */
function escapeCsvField(value) {
  if (value === null || value === undefined) {
    return '';
  }
  const str = String(value);
  if (/[",\r\n]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

/**
 * Serializes an array of plant objects into an RFC-4180 compliant CSV string
 * containing all 13 original spreadsheet columns.
 * @param {Array<object>} plants
 * @returns {string}
 */
export function plantsToCsv(plants) {
  const headerRow = CSV_COLUMNS.map((col) => escapeCsvField(col.header)).join(',');
  const dataRows = plants.map((plant) =>
    CSV_COLUMNS.map((col) => escapeCsvField(col.get(plant))).join(',')
  );
  return [headerRow, ...dataRows].join('\r\n');
}

/**
 * Formats an array of plants into a readable plain-text nursery shopping / garden list.
 * @param {Array<object>} plants
 * @returns {string}
 */
export function plantsToPlainText(plants) {
  return plants
    .map((p) => {
      const common = p.common ? ` (${p.common})` : '';
      const size =
        p.matureHeight || p.matureWidth
          ? `${p.matureHeight || '?'} × ${p.matureWidth || '?'}`
          : '';
      const parts = [
        `${p.botanical}${common}`,
        size,
        p.category,
        p.coNative ? `CO Native: ${p.coNative}` : '',
        p.invasive ? `Status: ${p.invasive}` : '',
      ].filter(Boolean);
      return parts.join(' | ');
    })
    .join('\n');
}

/**
 * Extracts a clean botanical search term for external reference links (strips `(aka ...)`,
 * takes the first entry in comma/slash lists, and removes cultivar quotes).
 * @param {string|null|undefined} botanical
 * @returns {string}
 */
export function getReferenceSearchTerm(botanical) {
  if (!botanical) {
    return '';
  }
  let term = String(botanical)
    .replace(/\([^)]*\)/g, '')
    .split(',')[0]
    .split('/')[0]
    .replace(/'[^']*'/g, '')
    .replace(/\s+×\s+/g, ' ')
    .replace(/\s+x\s+/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return term;
}
