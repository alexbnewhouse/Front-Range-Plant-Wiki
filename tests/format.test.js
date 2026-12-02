import test from 'node:test';
import assert from 'node:assert/strict';

import {
  escapeHtml,
  formatBotanicalHtml,
  getInvasiveSeverity,
  getReferenceSearchTerm,
  plantsToCsv,
  plantsToPlainText,
} from '../js/format.js';

test('escapeHtml escapes HTML special characters', () => {
  assert.equal(escapeHtml('<script>"a & b"</script>'), '&lt;script&gt;&quot;a &amp; b&quot;&lt;/script&gt;');
  assert.equal(escapeHtml(null), '');
});

test('formatBotanicalHtml italicizes Latin words while keeping cultivars, ranks, and × upright', () => {
  assert.equal(formatBotanicalHtml('Centranthus ruber'), '<i>Centranthus ruber</i>');
  assert.equal(
    formatBotanicalHtml("Calamagrostis x acutiflora 'Stricta'"),
    "<i>Calamagrostis</i> × <i>acutiflora</i> 'Stricta'"
  );
  assert.equal(
    formatBotanicalHtml('Tanacetum densum var. amani'),
    '<i>Tanacetum densum</i> var. <i>amani</i>'
  );
  assert.equal(
    formatBotanicalHtml('Euphorbia epithymoides (aka E. polychroma)'),
    '<i>Euphorbia epithymoides</i> <span class="aka">(aka <i>E. polychroma</i>)</span>'
  );
  assert.equal(
    formatBotanicalHtml("Robinia pseudoacacia, R. x 'Idaho'"),
    "<i>Robinia pseudoacacia</i>, <i>R.</i> × 'Idaho'"
  );
});

test('getInvasiveSeverity maps CDA noxious and aggressive statuses', () => {
  assert.equal(getInvasiveSeverity('CO List A'), 'list-a');
  assert.equal(getInvasiveSeverity('CO List B'), 'list-bc');
  assert.equal(getInvasiveSeverity('CO Watch List'), 'watch');
  assert.equal(getInvasiveSeverity('Aggressive'), 'aggressive');
  assert.equal(getInvasiveSeverity(null), null);
});

test('getReferenceSearchTerm cleans (aka ...), comma lists, and cultivars', () => {
  assert.equal(getReferenceSearchTerm('Euphorbia epithymoides (aka E. polychroma)'), 'Euphorbia epithymoides');
  assert.equal(getReferenceSearchTerm("Calamagrostis x acutiflora 'Stricta'"), 'Calamagrostis acutiflora');
  assert.equal(getReferenceSearchTerm('Clematis ligusticifolia, C. orientalis'), 'Clematis ligusticifolia');
  assert.equal(getReferenceSearchTerm('Gilia/Ipomopsis'), 'Gilia');
});

test('plantsToCsv and plantsToPlainText format plant records cleanly', () => {
  const sample = [
    {
      botanical: 'Centranthus ruber',
      common: 'red valerian, "Jupiter"',
      category: 'Perennial',
      matureHeight: '2–3 ft',
      matureWidth: '1.5–3 ft',
      coNative: 'No',
      invasive: 'Aggressive',
      plantPortrait: true,
      bookPage: 39,
    },
  ];
  const csv = plantsToCsv(sample);
  assert.ok(csv.includes('"red valerian, ""Jupiter"""'));
  assert.ok(csv.includes('Centranthus ruber'));

  const txt = plantsToPlainText(sample);
  assert.equal(
    txt,
    'Centranthus ruber (red valerian, "Jupiter") | 2–3 ft × 1.5–3 ft | Perennial | CO Native: No | Status: Aggressive'
  );
});
