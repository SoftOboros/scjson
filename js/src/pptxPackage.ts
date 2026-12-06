/**
 * Carrier and native object bindings for the SCJSON PowerPoint v1 package.
 * Agent Name: js-pptx-package
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
import { randomUUID } from 'node:crypto';
import { posix } from 'node:path';
import {
    A, BASELINE, CT, DS, MAX_EXPANDED, P, PK, R, XmlNode, PackageError, JsonObject,
    addRelationship, base64, digest, isObject, jsonObject, need, own, parseXml,
    partBytes, readArchive, related, relationPart, relationships, writeArchive, xmlBytes,
} from './pptxOpc.js';

const TAG_FIELDS = ['view', 'sheet', 'role', 'pair'] as const;
export const VIEW_NAMES = {tabular: ['TABULAR'], bubble: ['BUBBLE'], both: ['TABULAR', 'BUBBLE']} as const;
export type ViewMode = keyof typeof VIEW_NAMES;
export type View = typeof VIEW_NAMES.both[number];

export interface Descriptor {
    chart: string;
    host: JsonObject;
    view: View;
    sheet: string;
    role: string;
    pair?: string;
}

export interface Manifest {
    version: 1;
    instance: string;
    scope: 'complete' | 'selected';
    views: View[];
    roots: string[];
    charts: {id: string; encoding: 'base64'; digest: string; scjson: string}[];
    objects: Record<string, Descriptor>;
    pairs: Record<string, [string, string]>;
    omitted?: string[];
    positions: JsonObject;
}

function identifier(value: unknown): value is string {
    return typeof value === 'string' && /^[A-Z0-9][A-Z0-9_./:-]*$/u.test(value);
}

function distinct<T>(values: T[]): boolean {
    return new Set(values).size === values.length;
}

function equalMap(left: Record<string, string>, right: Record<string, string>): boolean {
    const keys = Object.keys(left);
    return keys.length === Object.keys(right).length && keys.every((key) => own(right, key) && left[key] === right[key]);
}

function validateManifest(payload: Buffer): {manifest: Manifest; charts: Map<string, Buffer>} {
    const value = jsonObject(payload);
    need(value.version === 1, 'unsupported-manifest-version');
    need(typeof value.instance === 'string' && /^[0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}$/u.test(value.instance),
        'invalid-baseline', 'Export instance must be a canonical uppercase UUID.');
    need(Array.isArray(value.views) && value.views.length && distinct(value.views)
        && value.views.every((view) => view === 'TABULAR' || view === 'BUBBLE'),
    'invalid-baseline', 'Expected one or both views.');
    need(value.scope === 'complete' || value.scope === 'selected', 'invalid-baseline', 'Unknown export scope.');
    need(Array.isArray(value.charts) && value.charts.length, 'invalid-baseline', 'Expected at least one saved chart.');
    const charts = new Map<string, Buffer>();
    for (const record of value.charts) {
        need(isObject(record) && typeof record.id === 'string' && record.id && !charts.has(record.id),
            'invalid-baseline', 'Invalid or duplicate chart ID.');
        need(record.encoding === 'base64', 'unsupported-baseline-encoding');
        const bytes = base64(record.scjson);
        need(digest(bytes) === record.digest, 'chart-digest-mismatch', record.id);
        jsonObject(bytes);
        charts.set(record.id, bytes);
    }
    need(Array.isArray(value.roots) && value.roots.length && distinct(value.roots)
        && value.roots.every((key) => charts.has(key)), 'invalid-baseline', 'Invalid root chart IDs.');
    need(isObject(value.positions), 'invalid-baseline', 'Expected authored position data.');
    need(isObject(value.objects) && Object.keys(value.objects).length && isObject(value.pairs),
        'invalid-baseline', 'Invalid object or pair inventory.');
    const omitted = value.omitted === undefined ? [] : value.omitted;
    need(Array.isArray(omitted) && distinct(omitted) && omitted.every((key) => own(value.objects, key))
        && (!omitted.length || value.scope === 'selected'), 'invalid-baseline', 'Invalid omitted object set.');
    for (const [key, obj] of Object.entries(value.objects)) {
        need(identifier(key) && isObject(obj) && charts.has(obj.chart) && isObject(obj.host)
            && Object.keys(obj.host).length && value.views.includes(obj.view) && identifier(obj.role) && identifier(obj.sheet),
        'invalid-baseline', 'Invalid object locator ' + key);
        if (own(obj, 'pair')) {
            need(own(value.pairs, obj.pair) && Array.isArray(value.pairs[obj.pair]) && value.pairs[obj.pair].includes(key),
                'invalid-baseline', 'Undeclared pair on ' + key);
        }
    }
    for (const [key, members] of Object.entries(value.pairs)) {
        need(identifier(key) && Array.isArray(members) && members.length === 2 && distinct(members)
            && members.every((member) => own(value.objects, member)), 'invalid-baseline', 'Invalid pair ' + key);
        const [left, right] = members.map((member) => value.objects[member]);
        need(left.chart === right.chart && left.view === right.view && left.sheet !== right.sheet
            && [left.role, right.role].sort().join('/') === 'INPUT/OUTPUT'
            && [left, right].every((obj) => obj.pair === key), 'invalid-baseline', 'Inconsistent pair ' + key);
    }
    return {manifest: value as Manifest, charts};
}

export class Baseline {
    readonly digest: string;
    readonly manifest: Manifest;
    readonly charts: Map<string, Buffer>;
    readonly instance: string;

    /** Verify an exact UTF-8 manifest before selecting attached or external chart data. */
    constructor(readonly payload: Buffer) {
        need(payload.length <= MAX_EXPANDED, 'baseline-size');
        try {
            const {manifest, charts} = validateManifest(payload);
            this.manifest = manifest;
            this.charts = charts;
            this.digest = digest(payload);
            this.instance = this.manifest.instance;
        } catch (error) {
            if (error instanceof PackageError) throw error;
            throw new PackageError('invalid-baseline', error.message);
        }
    }

    objectTags(key: string): Record<string, string> {
        need(own(this.manifest.objects, key), 'unknown-object', key);
        const object = this.manifest.objects[key];
        const tags = {SCJSON_INSTANCE: this.instance, SCJSON_BASELINE: this.digest, SCJSON_OBJECT: key};
        for (const name of TAG_FIELDS) {
            if (object[name] !== undefined) tags['SCJSON_' + name.toUpperCase()] = object[name];
        }
        return tags;
    }
}

type Parts = Map<string, Buffer>;

function presentation(parts: Parts) {
    const file = relationships(parts, '').byId;
    const ids = [...file].filter(([, node]) => node.get('Type') === R + '/officeDocument');
    need(ids.length === 1, 'missing-presentation');
    const path = related(parts, '', file, ids[0][0], 'officeDocument');
    const root = parseXml(partBytes(parts, path));
    need(root.is(P, 'presentation'), 'missing-presentation', path);
    return {path, root, rels: relationships(parts, path)};
}

function attachedBaseline(parts: Parts, {path, root, rels}: ReturnType<typeof presentation>): Baseline | undefined {
    let found: Baseline | undefined;
    for (const entry of root.first(P, 'custDataLst')?.childrenAt(P, 'custData') || []) {
        const store = parseXml(partBytes(parts, related(parts, path, rels.byId, entry.get('id', R), 'customXml')));
        if (!store.is(BASELINE, 'baseline')) continue;
        need(!found, 'multiple-baselines');
        need(store.get('version') === '1' && store.get('encoding') === 'base64' && !store.children.length,
            'unsupported-baseline-version');
        let payload: Buffer;
        try { payload = base64(store.text); } catch { throw new PackageError('invalid-baseline', 'invalid base64'); }
        need(digest(payload) === store.get('sha256'), 'baseline-digest-mismatch');
        found = new Baseline(payload);
    }
    return found;
}

export interface Binding {
    key: string;
    slidePart: string;
    shapeId: string;
    element: XmlNode;
    slideRoot: XmlNode;
}

export interface PackageInspection {
    baseline: Baseline;
    scope: Manifest['scope'];
    bindings: Map<string, Binding>;
    charts: Map<string, Buffer>;
    destinations: Map<string, string>;
}

function matchObjects(parts: Parts, {path, root, rels}: ReturnType<typeof presentation>, baseline: Baseline) {
    const byKey = new Map<string, Binding>();
    const sheets = new Map<string, string>();
    for (const slide of root.first(P, 'sldIdLst')?.childrenAt(P, 'sldId') || []) {
        const slidePart = related(parts, path, rels.byId, slide.get('id', R), 'slide');
        const slideRoot = parseXml(partBytes(parts, slidePart));
        const slideRels = relationships(parts, slidePart).byId;
        for (const props of slideRoot.walk(P, 'nvPr')) {
            const tagRef = props.first(P, 'custDataLst')?.first(P, 'tags');
            if (!tagRef) continue;
            const tagPart = related(parts, slidePart, slideRels, tagRef.get('id', R), 'tags');
            const entries = parseXml(partBytes(parts, tagPart)).childrenAt(P, 'tag');
            const tags = Object.fromEntries(entries.map((entry) => [entry.get('name'), entry.get('val')]));
            const nativeTags = Object.fromEntries(Object.entries(tags).filter(([name]) => name.startsWith('SCJSON_')));
            if (!Object.keys(nativeTags).length) continue;
            const key = tags.SCJSON_OBJECT || '';
            need(tags.SCJSON_INSTANCE === baseline.instance, 'export-instance-mismatch', key);
            need(tags.SCJSON_BASELINE === baseline.digest, 'baseline-digest-mismatch', key);
            need(!byKey.has(key), 'duplicate-object', key);
            need(entries.length === Object.keys(tags).length && equalMap(nativeTags, baseline.objectTags(key)),
                'object-identity-mismatch', key);
            const object = baseline.manifest.objects[key];
            const sheet = JSON.stringify([object.chart, object.view, object.sheet]);
            need(!sheets.has(sheet) || sheets.get(sheet) === slidePart, 'split-sheet', object.sheet);
            sheets.set(sheet, slidePart);
            const shapeId = props.parent?.first(P, 'cNvPr')?.get('id');
            const element = props.parent?.parent;
            need(shapeId && element, 'missing-shape-id', key);
            byKey.set(key, {key, slidePart, shapeId, element, slideRoot});
        }
    }
    return byKey;
}

/** Admit a complete export or a fragment bound to the original baseline and explicit scope. */
export async function inspectPackage(data: Buffer,
    {baseline, selected}: {baseline?: Baseline; selected?: Iterable<string>} = {}): Promise<PackageInspection> {
    try {
        const scope = selected === undefined ? undefined : new Set(selected);
        need(!scope || scope.size, 'empty-selection');
        const parts = await readArchive(data);
        const info = presentation(parts);
        const attached = attachedBaseline(parts, info);
        if (attached && baseline) need(attached.payload.equals(baseline.payload), 'baseline-digest-mismatch');
        need(attached || (baseline && scope), 'matching-baseline-required');
        const verified = attached || baseline;
        const bindings = matchObjects(parts, info, verified);
        const {manifest} = verified;
        const omitted = new Set(manifest.omitted || []);
        const available = new Set(Object.keys(manifest.objects).filter((key) => !omitted.has(key)));
        const requested = scope || available;
        need(bindings.size === requested.size
            && [...requested].every((key) => bindings.has(key) && available.has(key)),
        'requested-scope-mismatch');
        const destinations = new Map<string, string>();
        for (const [one, other] of Object.values(manifest.pairs)) {
            if (bindings.has(one) && bindings.has(other)) {
                destinations.set(one, bindings.get(other).slidePart);
                destinations.set(other, bindings.get(one).slidePart);
            }
        }
        return {baseline: verified, scope: scope ? 'selected' : manifest.scope,
            bindings, charts: attached ? verified.charts : new Map(), destinations};
    } catch (error) {
        if (error instanceof PackageError) throw error;
        throw new PackageError('invalid-package', error.message);
    }
}

function addType(types: XmlNode, part: string, contentType: string): void {
    const prefix = types.qualified.slice(0, -types.name.length);
    types.add(prefix + 'Override', {PartName: '/' + part, ContentType: contentType});
}

function presentationNodes(root: XmlNode): [string, string] {
    return [root.prefixFor(P, 'p'), root.prefixFor(R, 'r')];
}

/** Append namespaced carrier and native tags to an actual editable PresentationML deck. */
export async function tagAndAttach(data: Buffer, baseline: Baseline): Promise<Buffer> {
    const parts = await readArchive(data);
    const info = presentation(parts);
    const {path, root, rels} = info;
    const types = parseXml(partBytes(parts, '[Content_Types].xml'));
    need(types.is(CT, 'Types'), 'invalid-package', 'Invalid content types.');
    let count = 0;
    for (const slide of root.first(P, 'sldIdLst')?.childrenAt(P, 'sldId') || []) {
        const slidePart = related(parts, path, rels.byId, slide.get('id', R), 'slide');
        const slideRoot = parseXml(partBytes(parts, slidePart));
        const [p, r] = presentationNodes(slideRoot);
        const slideRels = relationships(parts, slidePart);
        let shapeId = 0;
        for (const name of slideRoot.walk(P, 'cNvPr')) {
            name.attributes.id = String(++shapeId);
            const key = name.get('name');
            if (!own(baseline.manifest.objects, key)) continue;
            const properties = name.parent?.first(P, 'nvPr');
            need(properties, 'missing-shape-id', key);
            const tagPart = 'ppt/tags/scjson' + ++count + '.xml';
            const tagList = new XmlNode('p:tagLst', {'xmlns:p': P});
            for (const [tag, value] of Object.entries(baseline.objectTags(key))) {
                tagList.add('p:tag', {name: tag, val: value});
            }
            parts.set(tagPart, xmlBytes(tagList));
            addType(types, tagPart, 'application/vnd.openxmlformats-officedocument.presentationml.tags+xml');
            const id = addRelationship(slideRels, 'tags', posix.relative(posix.dirname(slidePart), tagPart));
            const collection = properties.first(P, 'custDataLst')
                || properties.add(p + 'custDataLst', {}, properties.first(P, 'extLst'));
            collection.add(p + 'tags', {[r + 'id']: id});
        }
        parts.set(slidePart, xmlBytes(slideRoot));
        parts.set(relationPart(slidePart), xmlBytes(slideRels.root));
    }
    need(count === Object.keys(baseline.manifest.objects).length, 'requested-scope-mismatch');
    const [p, r] = presentationNodes(root);
    const item = 'customXml/item1.xml';
    const props = 'customXml/itemProps1.xml';
    const rid = addRelationship(rels, 'customXml', posix.relative(posix.dirname(path), item));
    const after = new Set(['photoAlbum', 'defaultTextStyle', 'modifyVerifier', 'extLst']);
    const collection = root.first(P, 'custDataLst') || root.add(p + 'custDataLst', {},
        root.children.find((node) => node.namespace === P && after.has(node.name)));
    collection.add(p + 'custData', {[r + 'id']: rid}, collection.first(P, 'tags'));
    const carrier = new XmlNode('baseline', {xmlns: BASELINE, version: '1', encoding: 'base64', sha256: baseline.digest});
    carrier.content.push(baseline.payload.toString('base64'));
    const properties = new XmlNode('ds:datastoreItem', {'xmlns:ds': DS, 'ds:itemID': '{' + randomUUID().toUpperCase() + '}'});
    properties.add('ds:schemaRefs');
    const itemRels = new XmlNode('Relationships', {xmlns: PK});
    itemRels.add('Relationship', {Id: 'rId1', Type: R + '/customXmlProps', Target: posix.basename(props)});
    addType(types, item, 'application/xml');
    addType(types, props, 'application/vnd.openxmlformats-officedocument.customXmlProperties+xml');
    for (const [file, doc] of [[path, root], [relationPart(path), rels.root], ['[Content_Types].xml', types],
        [item, carrier], [props, properties], [relationPart(item), itemRels]] as [string, XmlNode][]) {
        parts.set(file, xmlBytes(doc));
    }
    matchObjects(parts, info, baseline); // Verify the emitted native shape IDs before returning the package.
    return writeArchive(parts);
}
