/**
 * Native PPTX conformance at the JavaScript package and CLI boundaries.
 * Agent Name: js-pptx-tests
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const {Baseline, inspectPackage, VIEW_NAMES} = require('../dist/pptxPackage.js');
const {A, P, partBytes, parseXml, readArchive, writeArchive, xmlBytes} = require('../dist/pptxOpc.js');
const {reviewLayout} = require('../dist/pptxLayout.js');


const source = Buffer.from(JSON.stringify({
  version: 1, datamodel_attribute: 'null', initial: ['Working'], state_order: ['state', 'final'],
  state: [{id: 'Working', initial_attribute: ['Ready'], state: [{
    id: 'Ready', other_attributes: {POSITION_X: '210.125', position_y: '132', vendorID: 'ABC', vendorId: 'xyz'},
    transition: [{event: 'go', target: ['Done']}, {event: 'again'}],
  }]}],
  final: [{id: 'Done'}],
}, null, 2) + '\n');

function exportFixture(bytes, view) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'scjson-pptx-fixture-'));
  try {
    const input = path.join(folder, 'source.scjson');
    const deck = path.join(folder, 'deck.pptx');
    const manifest = path.join(folder, 'baseline.json');
    fs.writeFileSync(input, bytes);
    const result = spawnSync(process.execPath, [path.resolve(__dirname, '../bin/scjson.js'),
      'pptx', 'export', input, '--view', view, '-o', deck, '--baseline-out', manifest], {encoding: 'utf8'});
    if (result.status !== 0) throw new Error(result.stderr || result.error?.message || 'PPTX fixture export failed.');
    return {data: fs.readFileSync(deck), baseline: new Baseline(fs.readFileSync(manifest))};
  } finally {
    fs.rmSync(folder, {recursive: true, force: true});
  }
}

describe('native PowerPoint interchange', () => {
  for (const view of Object.keys(VIEW_NAMES)) {
    test('recovers exact chart bytes in ' + view, async () => {
      const {data} = exportFixture(source, view);
      const admitted = await inspectPackage(data);
      const review = reviewLayout(admitted);
      expect(admitted.baseline.manifest.views).toEqual(VIEW_NAMES[view]);
      expect([...admitted.charts.values()]).toEqual([source]);
      expect(review).toMatchObject({changes: [], conflicts: [], diagnostics: []});
      expect(admitted.destinations.size).toBe(view === 'tabular' ? 0 : 2);
    });
  }

  test('recognizes a tagged state move and preserves the other authored values', async () => {
    const {data} = exportFixture(source, 'bubble');
    const original = await inspectPackage(data);
    const key = Object.keys(original.baseline.manifest.objects).find((name) =>
      original.baseline.manifest.objects[name].role === 'STATE' &&
      original.baseline.manifest.objects[name].host.state?.join('/') === 'Working/Ready');
    const parts = await readArchive(data);
    const {shapeId, slidePart} = original.bindings.get(key);
    const slide = parseXml(partBytes(parts, slidePart));
    const native = [...slide.walk(P, 'cNvPr')].find((name) => name.get('id') === shapeId).parent.parent;
    const origin = native.first(P, 'spPr').first(A, 'xfrm').first(A, 'off');
    origin.attributes.x = String(Number(origin.get('x')) + 20*9525);
    parts.set(slidePart, xmlBytes(slide));
    const review = reviewLayout(await inspectPackage(await writeArchive(parts)));
    expect(review).toMatchObject({conflicts: [], diagnostics: [],
      changes: [{field: {chart: 'CHART', kind: 'state', owner: ['Working', 'Ready'], name: 'x'}, before: '210.125'}]});
    const updated = review.apply([1]).get('CHART');
    const given = JSON.parse(source.toString('utf8'));
    const moved = updated.state[0].state[0].other_attributes.POSITION_X;
    expect(typeof moved).toBe('string');
    expect(Number(moved)).toBeCloseTo(230.125, 3);
    given.state[0].state[0].other_attributes.POSITION_X = moved;
    expect(updated).toEqual(given);
  });

  test('checks matching bytes, explicit scope, and current chart for a fragment', async () => {
    const {data, baseline} = exportFixture(source, 'bubble');
    const parts = await readArchive(data);
    const name = 'ppt/presentation.xml';
    const container = parseXml(partBytes(parts, name));
    const carrier = container.first(P, 'custDataLst');
    container.children.splice(container.children.indexOf(carrier), 1);
    container.content.splice(container.content.indexOf(carrier), 1);
    parts.set(name, xmlBytes(container));
    const fragment = await writeArchive(parts);
    await expect(inspectPackage(fragment)).rejects.toMatchObject({code: 'matching-baseline-required'});
    const selected = Object.keys(baseline.manifest.objects);
    const wrong = new Baseline(Buffer.from(JSON.stringify({...baseline.manifest,
      instance: '00000000-0000-4000-8000-000000000002'})));
    await expect(inspectPackage(fragment, {baseline: wrong, selected})).rejects.toMatchObject({code: 'export-instance-mismatch'});
    const scoped = await inspectPackage(fragment, {baseline, selected});
    expect(scoped.scope).toBe('selected');
    expect(() => reviewLayout(scoped)).toThrow('fragment-current-required');
    const current = new Map([['CHART', JSON.parse(source.toString('utf8'))]]);
    expect(reviewLayout(scoped, current)).toMatchObject({changes: [], conflicts: [], diagnostics: []});
  });

  test('the public CLI round-trips output files with a selectable review', () => {
    const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'scjson-pptx-'));
    const cli = (...args) => spawnSync(process.execPath, [path.resolve(__dirname, '../bin/scjson.js'), ...args], {encoding: 'utf8'});
    const input = path.join(folder, 'source.scjson'), file = path.join(folder, 'deck.pptx');
    const result = path.join(folder, 'result.scjson'), review = path.join(folder, 'review.json');
    try {
      fs.writeFileSync(input, source);
      const exported = cli('pptx', 'export', input, '-o', file, '--view', 'both');
      expect(exported).toMatchObject({status: 0, stderr: ''});
      const imported = cli('pptx', 'import', file, '-o', result, '--review', review, '--accept-all');
      expect(imported).toMatchObject({status: 0, stderr: ''});
      expect(fs.readFileSync(result)).toEqual(source);
      expect(JSON.parse(fs.readFileSync(review, 'utf8'))).toEqual({
        scope: 'complete', views: ['TABULAR', 'BUBBLE'], changes: [], conflicts: [], diagnostics: [],
      });
    } finally {
      fs.rmSync(folder, {recursive: true, force: true});
    }
  });
});
