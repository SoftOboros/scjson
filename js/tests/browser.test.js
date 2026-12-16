/**
 * Agent Name: js-browser-resolution
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */

const manifest = require('../package.json');

// Simulate the empty core modules supplied by a browser-aware bundler.
jest.mock('fs', () => ({}));
jest.mock('path', () => ({}));
const { xmlToJson } = require('../dist/browser.cjs');

const xml = '<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:xi="http://www.w3.org/2001/XInclude">' +
  '<xi:include href="child.scxml"/></scxml>';

test('the browser build excludes Node filesystem modules', () => {
  expect(manifest.browser).toMatchObject({ fs: false, path: false });
  expect(() => xmlToJson(xml, { xinclude: 'resolve', xincludeBasePath: '.' }))
    .toThrow(/xincludeLoader/);
  expect(() => xmlToJson(xml, { xinclude: 'resolve' })).toThrow(/No XInclude loader/);
});

test('an explicit browser loader resolves includes before any filesystem access', () => {
  const loader = jest.fn(() => '<state xmlns="http://www.w3.org/2005/07/scxml" id="ok"/>');
  const output = xmlToJson(xml, { xinclude: 'resolve', xincludeLoader: loader, xincludeBasePath: '.' });
  expect(loader).toHaveBeenCalledWith('child.scxml');
  expect(output.valid).toBe(true);
  expect(JSON.parse(output.result).state[0].id).toBe('ok');
});
