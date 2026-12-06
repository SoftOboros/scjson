/**
 * Apply reviewed PowerPoint layout without modifying chart behavior.
 * Agent Name: js-pptx-layout
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
import { isDeepStrictEqual } from 'node:util';
import { A, P, XmlNode, JsonObject, isObject, jsonObject, need, own } from './pptxOpc.js';
import { Descriptor, PackageInspection } from './pptxPackage.js';

export const EMU_PER_PIXEL = 9525;
const TOLERANCE = 0.01 / 0.75;
export const TABLE = 'pptx_table_layout';
export const DRAWING = 'transition_drawing';
export const AXES = ['x', 'y'] as const;
export const STATE_KINDS = ['state', 'parallel', 'final', 'history'] as const;
const BRANCH_FIELDS = new Set(['tag', 'label', 'route']);
const ROUTE_COMMANDS = {moveTo: ['start'], lnTo: ['end'], cubicBezTo: ['first', 'second', 'end']} as const;
export type Axis = typeof AXES[number];
export type Point = Record<Axis, number>;
type Matrix = [number, number, number, number, number, number];
const DECIMAL = /^([+-]?)(\d+|\d*\.\d+|\d+\.)(?:[eE]([+-]?\d{1,3}))?$/u;
const clone = <T>(data: T): T => structuredClone(data);

function aliases(axis: Axis): string[] {
    return ['position_' + axis, 'POSITION_' + axis.toUpperCase(), 'position' + axis.toUpperCase(),
        'pos_' + axis, 'pos' + axis.toUpperCase()];
}

/** Keep lexical coordinate precision for table cells and preserve aliases on apply. */
export function decimal(value: unknown): string {
    const text = String(value).trim();
    const match = DECIMAL.exec(text);
    if (!match || !Number.isFinite(Number(text)) || Math.abs(Number(text)) >= 1e10) {
        throw new Error('Invalid decimal coordinate: ' + text);
    }
    const [left, right = ''] = match[2].split('.');
    const digits = left + right;
    if (!/[1-9]/u.test(digits)) return '0';
    const pivot = left.length + Number(match[3] || 0);
    const unit = pivot <= 0 ? '0' : digits.slice(0, pivot).padEnd(pivot, '0');
    const fraction = pivot < 0 ? '0'.repeat(-pivot) + digits : digits.slice(pivot);
    const base = unit.replace(/^0+(?=\d)/u, '') || '0';
    const fractional = fraction.replace(/0+$/u, '');
    return (match[1] === '-' ? '-' : '') + base + (fractional ? '.' + fractional : '');
}

export function number(value: unknown): number {
    return Number(decimal(value));
}

export function coordinates(attrs: JsonObject, axis: Axis): {
    authored: string | undefined; spellings: [string, unknown][];
} {
    const spellings: [string, unknown][] = aliases(axis).filter((key) => own(attrs, key)).map((key) => [key, attrs[key]]);
    if (own(attrs, 'position')) {
        const legacy = attrs.position;
        if (isObject(legacy)) spellings.push(['position', legacy[axis]]);
        else {
            const parts = String(legacy).split(',');
            if (parts.length !== 2) throw new Error('Invalid legacy state position.');
            spellings.push(['position', parts[AXES.indexOf(axis)]]);
        }
    }
    const values = new Set(spellings.map(([, value]) => decimal(value)));
    if (values.size > 1) throw new Error('Conflicting state ' + axis + ' position spellings.');
    return {authored: values.values().next().value, spellings};
}

function stateAt(chart: JsonObject, path: string[]): JsonObject {
    if (!Array.isArray(path) || !path.length || path.some((key) => typeof key !== 'string')) {
        throw new Error('A state locator must give its scoped ID path.');
    }
    let container = chart;
    for (const key of path) {
        const anonymous = /^@(state|parallel|final|history):(\d+)$/u.exec(key);
        const matches = anonymous
            ? [container[anonymous[1]]?.[Number(anonymous[2])]].filter((node) => node && !node.id)
            : STATE_KINDS.flatMap((kind) => container[kind] || []).filter((node) => node.id === key);
        if (matches.length !== 1) throw new Error('State identity is missing or ambiguous: ' + key + '.');
        container = matches[0];
    }
    return container;
}

function transitionAt(chart: JsonObject, host: JsonObject): JsonObject {
    const {source, transition, target, target_id: targetId} = host;
    if (![transition, target].every((value) => Number.isInteger(value) && value >= 0)) {
        throw new Error('Invalid transition or branch ordinal.');
    }
    const branch = stateAt(chart, source).transition?.[transition];
    if (!branch || branch.target?.[target] !== targetId || branch.target.filter((id: string) => id === targetId).length !== 1) {
        throw new Error('Ambiguous transition target mapping.');
    }
    return branch;
}

export function jsonAttribute(node: JsonObject, key: string, fallback: JsonObject | string): {
    value: JsonObject; lexical: boolean;
} {
    const raw = node.other_attributes?.[key] ?? fallback;
    const lexical = typeof raw === 'string';
    const value = lexical ? jsonObject(Buffer.from(raw, 'utf8')) : clone(raw);
    if (!isObject(value) || value.version !== 1) throw new Error('Expected version 1 ' + key + '.');
    return {value, lexical};
}

function drawingHalf(chart: JsonObject, host: JsonObject, seed?: JsonObject) {
    const direction = host.direction;
    if (!['local', 'outgoing', 'incoming'].includes(direction)) throw new Error('Invalid branch tag direction.');
    const transition = transitionAt(chart, host);
    const {value, lexical} = jsonAttribute(transition, DRAWING, '{"version":1,"branches":[]}');
    const matches = value.branches.filter((branch: JsonObject) => branch.target === host.target_id);
    if (matches.length > 1) throw new Error('Expected one drawing branch per authored target.');
    let [branch] = matches;
    if (!branch && seed) {
        branch = {target: host.target_id, ...Object.fromEntries(Object.entries(seed.sheets)
            .map(([key, sheet]) => [key, {sheet}]))};
        value.branches.push(branch);
    }
    if (seed) {
        for (const [key, sheet] of Object.entries(seed.sheets)) {
            const half = branch[key] ||= {sheet};
            if (half.sheet !== sheet || (own(branch, 'local') && Object.keys(seed.sheets).length > 1)) {
                throw new Error('The authored drawing uses another sheet.');
            }
        }
    }
    return {transition, drawing: value, lexical, half: branch?.[direction] || {}};
}

function branchPoint(half: JsonObject, field: LayoutField, seed?: JsonObject): JsonObject {
    if (field.kind === 'tag' || field.kind === 'label') {
        if (seed) half[field.kind] ??= clone(seed.geometry);
        return (field.kind === 'tag' ? half.tag?.origin : half.label) || {};
    }
    if (seed) half.path ??= clone(seed.geometry);
    if (!half.path) return {};
    const names = field.name.split('.');
    return names.length === 3 ? half.path.segments[Number(names[0])][names[1]] : half.path[names[0]];
}

export interface LayoutField {
    chart: string;
    kind: 'state' | 'tag' | 'label' | 'route' | 'table';
    owner: unknown[];
    name: string;
}

export interface LayoutChange {
    field: LayoutField;
    before: unknown;
    after: unknown;
}

export interface LayoutConflict {
    field: LayoutField;
    chart_value: unknown;
    deck_values: unknown[];
}

interface Candidate {field: LayoutField; value: any; baseline: any; physical: boolean; seed?: JsonObject}

function axisOf(field: LayoutField): Axis {
    return field.name.slice(field.name.lastIndexOf('.')+1) as Axis;
}

function branchHost(field: LayoutField): JsonObject {
    const [source, transition, target, target_id, direction] = field.owner;
    return {source, transition, target, target_id, direction};
}

function savedValue(chart: JsonObject, field: LayoutField): unknown {
    if (field.kind === 'state') {
        return coordinates(stateAt(chart, field.owner as string[]).other_attributes || {}, axisOf(field)).authored;
    }
    if (BRANCH_FIELDS.has(field.kind)) {
        const point = branchPoint(drawingHalf(chart, branchHost(field)).half, field);
        const value = point[axisOf(field)];
        return value === undefined ? value : decimal(value);
    }
    const {value} = jsonAttribute(chart, TABLE, {version: 1, tables: {}});
    return value.tables[String(field.owner[0])]?.[field.name];
}

function writeValue(chart: JsonObject, field: LayoutField, value: any, seed?: JsonObject): void {
    if (field.kind === 'state') {
        const node = stateAt(chart, field.owner as string[]);
        const attrs = node.other_attributes ||= {};
        const axis = axisOf(field);
        const {spellings} = coordinates(attrs, axis);
        for (const [key, old] of spellings.length ? spellings : [['position_' + axis, '']]) {
            const output = typeof old === 'string' ? decimal(value) : number(value);
            if (key !== 'position') attrs[key] = output;
            else if (isObject(attrs[key])) attrs[key][axis] = output;
            else {
                const parts = attrs[key].split(',');
                parts[AXES.indexOf(axis)] = output;
                attrs[key] = parts.join(',');
            }
        }
    } else if (BRANCH_FIELDS.has(field.kind)) {
        const {transition, drawing, lexical, half} = drawingHalf(chart, branchHost(field), seed);
        branchPoint(half, field, seed)[axisOf(field)] = number(value);
        (transition.other_attributes ||= {})[DRAWING] = lexical ? JSON.stringify(drawing) : drawing;
    } else {
        const {value: layout} = jsonAttribute(chart, TABLE, {version: 1, tables: {}});
        const key = String(field.owner[0]);
        if (!own(layout.tables, key)) {
            Object.defineProperty(layout.tables, key, {value: {}, writable: true, enumerable: true, configurable: true});
        }
        layout.tables[key][field.name] = clone(value);
        (chart.other_attributes ||= {})[TABLE] = JSON.stringify(layout);
    }
}

function compose(left: Matrix, right: Matrix): Matrix {
    const [a, b, c, d, x, y] = left;
    const [e, f, g, h, u, v] = right;
    return [a*e+c*f, b*e+d*f, a*g+c*h, b*g+d*h, a*u+c*v+x, b*u+d*v+y];
}

function inverse(matrix: Matrix): Matrix {
    const [a, b, c, d, x, y] = matrix;
    const determinant = a*d-b*c;
    if (Math.abs(determinant) < 1e-12) throw new Error('Singular sheet frame.');
    return [d/determinant, -b/determinant, -c/determinant, a/determinant,
        (c*y-d*x)/determinant, (b*x-a*y)/determinant];
}

function numeric(value: string | undefined): number {
    if (value === undefined || !/^[+-]?\d+$/u.test(value)) throw new Error('Invalid native transform coordinate.');
    const result = Number(value);
    if (!Number.isSafeInteger(result)) throw new Error('Native transform coordinate is out of range.');
    return result;
}

function transform(element: XmlNode, group = false): {matrix: Matrix; width: number; height: number} {
    const native = element.first(P, group ? 'grpSpPr' : 'spPr')?.first(A, 'xfrm') || element.first(P, 'xfrm');
    if (!native) throw new Error('Missing native object transform.');
    function pair(name: string, keys: string[]): number[] {
        const child = native.first(A, name);
        if (!child) throw new Error('Missing native transform ' + name + '.');
        return keys.map((key) => numeric(child.get(key))/EMU_PER_PIXEL);
    }
    const [x, y] = pair('off', ['x', 'y']);
    const [width, height] = pair('ext', ['cx', 'cy']);
    const scaleX = ['1', 'true'].includes(native.get('flipH')) ? -1 : 1;
    const scaleY = ['1', 'true'].includes(native.get('flipV')) ? -1 : 1;
    const phi = numeric(native.get('rot') || '0') * Math.PI / 10800000;
    const [a, b, c, d] = [Math.cos(phi)*scaleX, Math.sin(phi)*scaleX, -Math.sin(phi)*scaleY, Math.cos(phi)*scaleY];
    let matrix: Matrix = [a, b, c, d, x+width/2-(a*width+c*height)/2, y+height/2-(b*width+d*height)/2];
    if (group) {
        const [u, v] = pair('chOff', ['x', 'y']);
        const [childW, childH] = pair('chExt', ['cx', 'cy']);
        if (Math.min(childW, childH) <= 0) throw new Error('Singular enclosing group.');
        matrix = compose(matrix, [width/childW, 0, 0, height/childH, -u*width/childW, -v*height/childH]);
    }
    return {matrix, width, height};
}

function nativeMatrix(element: XmlNode): ReturnType<typeof transform> {
    const native = transform(element);
    for (let parent = element.parent; parent; parent = parent.parent) {
        if (parent.is(P, 'grpSp')) native.matrix = compose(transform(parent, true).matrix, native.matrix);
    }
    return native;
}

function frameMatrix(element: XmlNode, dimensions: [number, number]): Matrix {
    const {matrix, width, height} = nativeMatrix(element);
    const [w, h] = dimensions;
    if (Math.min(width, height, w, h) <= 0) throw new Error('Singular sheet frame.');
    return inverse(compose(matrix, [width/w, 0, 0, height/h, 0, 0]));
}

const round = (value: number): number => Number(value.toFixed(8));

function caption(element: XmlNode): string {
    return [...element.walk(A, 't')].map((child) => child.text).join('');
}

function change(value: any, original: any, physical: boolean, coordinate = false): boolean {
    if (value === undefined || original === undefined) return value !== original;
    if (coordinate) {
        return physical ? Math.abs(number(value)-number(original)) > TOLERANCE : decimal(value) !== decimal(original);
    }
    if (Array.isArray(value) && Array.isArray(original) && value.length === original.length) {
        return value.some((item, index) => change(item, original[index], physical));
    }
    if (isObject(value) && isObject(original)) {
        const keys = Object.keys(value);
        return keys.length !== Object.keys(original).length ||
            keys.some((key) => !own(original, key) || change(value[key], original[key], physical));
    }
    if (typeof value === 'number' && typeof original === 'number') {
        return Math.abs(value-original) > (physical ? TOLERANCE : 0);
    }
    return !isDeepStrictEqual(value, original);
}

function ownerFor(host: JsonObject): unknown[] {
    return [host.source, host.transition, host.target, host.target_id, host.direction];
}

function routePoints(element: XmlNode, matrix: Matrix, w: number, h: number) {
    const paths = [...element.walk(A, 'path')];
    if (paths.length !== 1) throw new Error('Expected one editable freeform path.');
    const [path] = paths;
    const pathWidth = numeric(path.get('w') || '0'), pathHeight = numeric(path.get('h') || '0');
    if (Math.min(pathWidth, pathHeight) <= 0) throw new Error('Invalid freeform coordinate extent.');
    const [a, b, c, d, x, y] = matrix;
    const points: Record<string, number> = {};
    const commands = path.children.map((command, index) => {
        const kind = command.name;
        const expected = command.namespace === A && ROUTE_COMMANDS[kind];
        const nodes = command.childrenAt(A, 'pt');
        if (!expected || nodes.length !== expected.length || ((index === 0) !== (kind === 'moveTo'))) {
            throw new Error('Unsupported freeform segment sequence.');
        }
        expected.forEach((name: string, i: number) => {
            const u = numeric(nodes[i].get('x')) * w / pathWidth;
            const v = numeric(nodes[i].get('y')) * h / pathHeight;
            const base = index ? (index-1) + '.' + name : name;
            points[base + '.x'] = round(a*u + c*v + x);
            points[base + '.y'] = round(b*u + d*v + y);
        });
        return kind;
    });
    return {commands, points};
}

function *tableObservations(chart: string, owner: string, element: XmlNode, matrix: Matrix, origin: Point,
    observation: JsonObject, issues: string[]): Iterable<Candidate> {
    const {values} = observation;
    const [a, , , d] = matrix;
    const tables = [...element.walk(A, 'tbl')];
    if (tables.length !== 1) throw new Error('Expected one editable table.');
    const [table] = tables;
    const widths = table.first(A, 'tblGrid').childrenAt(A, 'gridCol')
        .map((column) => round(numeric(column.get('w'))/EMU_PER_PIXEL*a));
    const rows = new Map<string, XmlNode[]>();
    const heights: Record<string, number> = Object.create(null);
    for (const row of table.childrenAt(A, 'tr')) {
        const cells = row.childrenAt(A, 'tc');
        if (cells.length !== widths.length) throw new Error('Unexpected native table cell count.');
        const key = caption(cells[0]).trim();
        if (!key || rows.has(key)) throw new Error('Missing or duplicate native table row identity.');
        rows.set(key, cells);
        heights[key] = round(numeric(row.get('h'))/EMU_PER_PIXEL*d);
    }
    if (new Set(values.row_order).size !== rows.size || values.row_order.some((key: string) => !rows.has(key))
        || widths.length !== values.column_widths.length) {
        throw new Error('The native table no longer covers the reviewed rows and columns.');
    }
    for (const [row, texts] of Object.entries(observation.captions || {})) {
        if (Object.entries(texts).some(([column, expected]) => caption(rows.get(row)[Number(column)]) !== expected)) {
            issues.push('Chart-derived table text changed in ' + row + '.');
        }
    }
    for (const [name, value] of Object.entries({origin, row_order: [...rows.keys()], column_widths: widths, row_heights: heights})) {
        yield {field: {chart, kind: 'table', owner: [owner], name}, value, baseline: values[name], physical: name !== 'row_order'};
    }
    for (const cell of observation.coordinate_cells || []) {
        const {row, column, axis} = cell;
        if (!AXES.includes(axis) || !Number.isInteger(column) || column <= 0 || column >= widths.length) {
            throw new Error('Invalid coordinate cell mapping.');
        }
        let value: string;
        try {
            value = decimal(caption(rows.get(row)[column]));
        } catch {
            issues.push('Invalid ' + axis + ' coordinate in row ' + row + '.');
            continue;
        }
        yield {field: {chart, kind: 'state', owner: cell.state, name: axis}, value, baseline: decimal(cell.baseline), physical: false};
    }
}

function *observe(descriptor: Descriptor, observation: JsonObject, element: XmlNode,
    frame: Matrix, issues: string[]): Iterable<Candidate> {
    const {chart, host} = descriptor;
    const {kind, values, seed} = observation;
    if (own(values, 'caption') && caption(element) !== values.caption) issues.push('Chart-derived caption changed.');
    if (kind === 'caption') return;
    const {matrix: native, width, height} = nativeMatrix(element);
    const matrix = compose(frame, native);
    if (kind === 'route') {
        const {commands, points} = routePoints(element, matrix, width, height);
        if (!isDeepStrictEqual(commands, values.commands) || !isDeepStrictEqual(
            Object.keys(points).sort(), Object.keys(values.points).sort())) throw new Error('The route changes its segment sequence.');
        for (const [name, value] of Object.entries(points)) {
            yield {field: {chart, kind, owner: ownerFor(host), name}, value, baseline: values.points[name], physical: true, seed};
        }
        return;
    }
    const [a, b, c, d, x, y] = matrix;
    const sx = Math.hypot(a, b), sy = Math.hypot(c, d);
    const angle = number(values.rotation ?? 0)*Math.PI/180;
    const cosine = Math.cos(angle), sine = Math.sin(angle);
    if (Math.min(sx, sy) <= 0 || Math.max(Math.abs(a/sx-cosine), Math.abs(b/sx-sine),
        Math.abs(c/sy+sine), Math.abs(d/sy-cosine)) > 1e-6) throw new Error('The object changes orientation relative to its sheet.');
    const origin = {x: round(x+(a*width+c*height-sx*width)/2), y: round(y+(b*width+d*height-sy*height)/2)};
    if (values.size && change([round(width*sx), round(height*sy)], values.size, true)) {
        throw new Error('The object changes size relative to its sheet.');
    }
    if (kind === 'table') {
        yield* tableObservations(chart, host.table, element, matrix, origin, observation, issues);
    } else if (kind === 'state' || kind === 'tag' || kind === 'label') {
        const owner = kind === 'state' ? host.state : ownerFor(host);
        for (const axis of kind === 'state' ? (values.axes || AXES) : AXES) {
            yield {field: {chart, kind, owner, name: axis}, value: origin[axis],
                baseline: values.origin[axis], physical: true, seed};
        }
    } else {
        throw new Error('Unsupported editable object kind ' + kind + '.');
    }
}

function withoutLayout(node: JsonObject, owner = 'root'): JsonObject {
    const result = clone(node);
    function strip(element: JsonObject, kind: string): void {
        const attrs = element.other_attributes;
        const keys = kind === 'root' ? [TABLE] : kind === 'transition' ? [DRAWING] : ['position', ...aliases('x'), ...aliases('y')];
        if (isObject(attrs)) {
            for (const key of keys) delete attrs[key];
            if (Object.keys(attrs).length === 0) delete element.other_attributes;
        }
        for (const child of [...STATE_KINDS, 'transition']) {
            for (const item of element[child] || []) strip(item, child);
        }
    }
    strip(result, owner);
    return result;
}

function verifyBranch(original: JsonObject, current: JsonObject, field: LayoutField): void {
    if (!BRANCH_FIELDS.has(field.kind)) return;
    const host = branchHost(field);
    const old = stateAt(original, host.source).transition;
    const now = stateAt(current, host.source).transition;
    const identity = withoutLayout(old[host.transition], 'transition');
    const matches = old.map((row: JsonObject, i: number) => isDeepStrictEqual(withoutLayout(row, 'transition'), identity) ? i : -1)
        .filter((index: number) => index >= 0);
    if (matches.length > 1 && matches.some((index: number) => !isDeepStrictEqual(old[index], now[index]))) {
        throw new Error('Ambiguous transition order for indistinguishable siblings.');
    }
    if (field.kind === 'route') {
        const sequence = (doc: JsonObject) => drawingHalf(doc, host).half.path?.segments?.map((segment: JsonObject) => segment.kind);
        if (!isDeepStrictEqual(sequence(original), sequence(current))) throw new Error("The current chart changes the route's segment sequence.");
    }
}

export interface Review {
    changes: LayoutChange[];
    conflicts: LayoutConflict[];
    diagnostics: string[];
    apply(indices: number[]): Map<string, JsonObject>;
}

/** Recover reviewable sheet-local edits and preserve canonical chart behavior. */
export function reviewLayout(admitted: PackageInspection, current?: Map<string, JsonObject>): Review {
    need(current || admitted.charts.size, 'fragment-current-required');
    const {manifest, charts} = admitted.baseline;
    const wanted = new Set([...admitted.bindings.keys()].map((key) => manifest.objects[key].chart));
    const original = new Map([...charts].map(([key, payload]) => [key, jsonObject(payload)]));
    const documents = current || original;
    const diagnostics: string[] = [], conflicts: LayoutConflict[] = [], changes: LayoutChange[] = [];
    const seeds: (JsonObject | undefined)[] = [];
    const review: Review = {changes, conflicts, diagnostics, apply(indices) {
        const result = clone(documents);
        const selected = new Set(indices);
        need(indices.every((index) => Number.isInteger(index) && index >= 1 && index <= changes.length), 'unreviewed-layout-field');
        changes.forEach(({field, after}, n) => {
            if (selected.has(n+1)) writeValue(result.get(field.chart), field, after, seeds[n]);
        });
        return result;
    }};
    for (const key of wanted) {
        if (!documents.has(key) || !isDeepStrictEqual(withoutLayout(original.get(key)), withoutLayout(documents.get(key)))) {
            diagnostics.push('Stale chart behavior for ' + key + '.');
            return review;
        }
    }
    const descriptions = manifest.positions.observations || {};
    need(isObject(descriptions) && Object.entries(descriptions).every(([key, item]) =>
        own(manifest.objects, key) && isObject(item) && typeof item.kind === 'string'), 'invalid-layout-observations');
    const frameKey = (key: string, slide: string) => {
        const {chart, view, sheet} = manifest.objects[key];
        return JSON.stringify([slide, chart, view, sheet]);
    };
    const frames = new Map<string, Matrix | null>();
    const shapeCounts = new Map<XmlNode, Map<string, number>>();
    for (const [key, binding] of admitted.bindings) {
        const root = binding.slideRoot;
        if (!shapeCounts.has(root)) {
            const counts = new Map<string, number>();
            for (const shape of root.walk(P, 'cNvPr')) {
                const id = shape.get('id');
                counts.set(id, (counts.get(id) || 0)+1);
            }
            shapeCounts.set(root, counts);
        }
        need(shapeCounts.get(root).get(binding.shapeId) === 1, 'object-identity-mismatch', key);
        if (descriptions[key]?.kind !== 'frame') continue;
        const frame = frameKey(key, binding.slidePart);
        try {
            if (frames.has(frame)) throw new Error('duplicate sheet frame.');
            frames.set(frame, frameMatrix(binding.element, descriptions[key].dimensions));
        } catch (error) {
            diagnostics.push(key + ': ' + error.message);
            frames.set(frame, null);
        }
    }
    const candidates = new Map<string, Candidate[]>();
    for (const [key, binding] of admitted.bindings) {
        const observation = descriptions[key];
        if (!observation || observation.kind === 'frame') continue;
        const issues: string[] = [];
        try {
            const descriptor = manifest.objects[key];
            const frame = frames.get(frameKey(key, binding.slidePart));
            if (!frame) throw new Error('An intact sheet frame is required.');
            if (observation.kind === 'tag') {
                const valid = manifest.pairs[descriptor.pair]?.every((member) => {
                    const other = manifest.objects[member];
                    return other.host.direction === (other.role === 'OUTPUT' ? 'outgoing' : 'incoming')
                        && ['source', 'transition', 'target', 'target_id'].every((name) =>
                            isDeepStrictEqual(other.host[name], descriptor.host[name]));
                });
                if (!valid) throw new Error('Paired tags do not identify the same authored branch.');
            }
            for (const candidate of [...observe(descriptor, observation, binding.element, frame, issues)]) {
                if (!change(candidate.value, candidate.baseline, candidate.physical, candidate.field.kind !== 'table')) continue;
                const field = JSON.stringify(candidate.field);
                if (!candidates.has(field)) candidates.set(field, []);
                candidates.get(field).push(candidate);
            }
        } catch (error) {
            issues.push(error.message);
        }
        diagnostics.push(...issues.map((issue) => key + ': ' + issue));
    }
    for (const values of candidates.values()) {
        const {field, value, physical, seed} = values.find((item) => !item.physical) || values[0];
        try {
            const before = savedValue(original.get(field.chart), field);
            const saved = savedValue(documents.get(field.chart), field);
            const coordinate = field.kind !== 'table';
            verifyBranch(original.get(field.chart), documents.get(field.chart), field);
            if (values.some((item) => change(item.value, value, item.physical || physical, coordinate))) {
                diagnostics.push(JSON.stringify(field) + ': conflicting edits between views.');
                conflicts.push({field, chart_value: saved ?? null, deck_values: values.map((item) => item.value)});
                continue;
            }
            if (saved !== undefined && !change(value, saved, physical, coordinate)) continue;
            if (change(saved, before, false, coordinate)) {
                diagnostics.push(JSON.stringify(field) + ': position changed in both the chart and deck.');
                conflicts.push({field, chart_value: saved ?? null, deck_values: [value]});
                continue;
            }
            if (seed && BRANCH_FIELDS.has(field.kind)) {
                const {half} = drawingHalf(documents.get(field.chart), branchHost(field), seed);
                branchPoint(half, field, seed);
            }
            changes.push({field, before: saved ?? null, after: value});
            seeds.push(seed);
        } catch (error) {
            diagnostics.push(JSON.stringify(field) + ': ' + error.message);
        }
    }
    return review;
}
