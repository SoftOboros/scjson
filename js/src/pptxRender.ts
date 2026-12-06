/**
 * Render a canonical SCJSON chart as an editable PowerPoint presentation.
 * Agent Name: js-pptx-render
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
import { randomUUID } from 'node:crypto';
import { MAX_EXPANDED, digest, jsonObject, JsonObject, need, optionalModule, own } from './pptxOpc.js';
import { Baseline, Descriptor, Manifest, tagAndAttach, View, ViewMode, VIEW_NAMES } from './pptxPackage.js';
import { AXES, Axis, coordinates, DRAWING, jsonAttribute, number, Point, STATE_KINDS, TABLE } from './pptxLayout.js';

const PAGE = [1280, 720];
const FRAME = [1168, 606];
const STATE = [178, 64];
const TAG = [142, 30];
const TABLE_WIDTH = [76, 186, 68, 68, 135, 158, 181];
const COLORS = {state: 'DCEAFF', parallel: 'E1DDF9', final: 'BCECD9', history: 'FFF1C4', tag: 'CFECE8'};
type Rect = [number, number, number, number];
type StateKind = typeof STATE_KINDS[number];
type RawRoute = {start: Point; from: unknown; to: unknown; segments: JsonObject[]};
type Command = {name: 'moveTo' | 'lnTo' | 'cubicBezTo'; points: Record<string, Point>};
type Direction = 'outgoing' | 'incoming';

interface Mark {
    key: string;
    style: 'table' | 'frame' | 'tag' | 'path' | 'caption' | StateKind;
    host: JsonObject;
    role: string;
    rect: Rect;
    observation?: JsonObject;
    caption?: string;
    path?: Command[];
    rows?: Map<string, string[]>;
    link?: Sheet;
    pair?: string;
}

interface Sheet {
    key: string;
    view: View;
    title: string;
    marks: Mark[];
    counts: Record<Direction, number>;
}

interface State {
    key: string;
    scope: string[];
    raw: JsonObject;
    kind: StateKind;
    origin: Point;
    axes: Axis[];
    authored: Partial<Record<Axis, string>>;
    bubble: Sheet;
    tabular?: Sheet;
    detail?: Sheet;
}

interface Branch {state: State; ordinal: number; targets: string[]}
interface Row {key: string; text: string[]; state?: State; branch?: Branch}

function text(value: unknown): string {
    return String(value).replace(/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F\uFFFE\uFFFF]/gu, '')
        .trim().replace(/\s+/gu, ' ');
}

const point = (x: number, y: number): Point => ({x, y});
const pointAt = (raw: unknown): Point => point(number((raw as Point)?.x), number((raw as Point)?.y));
const pad = (sequence: number, width = 3): string => String(sequence).padStart(width, '0');
const event = (transition: JsonObject): string => text(transition.event || '(automatic)');
const title = (state: State): string => state.scope.join(' / ');
const fallbackInvoke = (invocation: JsonObject): string => text(invocation.src || invocation.srcexpr || '(inline or host supplied)');
const owner = (state: State): string | null => state.scope[state.scope.length-2] ?? null;

function children(node: JsonObject): [StateKind, JsonObject][] {
    const queues = Object.fromEntries(STATE_KINDS.map((kind) => [kind, (node[kind] || []).slice()]));
    const result: [StateKind, JsonObject][] = [];
    for (const kind of node.state_order || node.region_order || []) {
        if (!own(queues, kind) || !queues[kind].length) throw new Error('Invalid structural order.');
        result.push([kind, queues[kind].shift()]);
    }
    for (const kind of STATE_KINDS) {
        for (const element of queues[kind]) result.push([kind, element]);
    }
    return result;
}

function route(start: Point, end: Point, handles?: [Point, Point]): RawRoute {
    const segment = handles ? {kind: 'cubic', first: handles[0], second: handles[1], end} : {kind: 'line', end};
    return {from: 'free', to: 'free', start, segments: [segment]};
}

function commands(value: RawRoute): Command[] {
    if (!Array.isArray(value.segments) || !value.segments.length) throw new Error('A route needs a segment.');
    return [{name: 'moveTo', points: {start: pointAt(value.start)}}, ...value.segments.map((segment) => {
        const end = pointAt(segment.end);
        if (segment.kind === 'line') return {name: 'lnTo', points: {end}} as Command;
        if (segment.kind === 'cubic') return {name: 'cubicBezTo',
            points: {first: pointAt(segment.first), second: pointAt(segment.second), end}} as Command;
        throw new Error('Only line and cubic path segments are supported.');
    })];
}

function observed(kind: string, origin: Point, size: number[], caption: string, extra: JsonObject = {}) {
    return {kind, values: {origin, size, caption, ...extra}};
}

function box(origin: Point, width: number, height: number): Rect {
    return [origin.x, origin.y, width, height];
}

function routeBetween(source: State, target: State): RawRoute {
    const {x: sx, y: sy} = source.origin, {x: tx, y: ty} = target.origin;
    const [w, h] = STATE;
    if (source === target) {
        return route(point(sx+132, sy), point(sx+72, sy), [point(sx+184, sy-86), point(sx+20, sy-86)]);
    }
    if (Math.abs(sx-tx) > Math.abs(sy-ty)) {
        return route(point(sx+(tx>sx ? w : 0), sy+h/2), point(tx+(tx>sx ? 0 : w), ty+h/2));
    }
    return route(point(sx+w/2, sy+(ty>sy ? h : 0)), point(tx+w/2, ty+(ty>sy ? 0 : h)));
}

interface TagGeometry {origin: Point; width: number; height: number; rotation: number}

function tagAnchor(tag: TagGeometry, tip: boolean): Point {
    const r = tag.width/2, direction = tip ? 1 : -1;
    const angle = tag.rotation*Math.PI/180;
    return point(tag.origin.x+r+direction*r*Math.cos(angle),
        tag.origin.y+tag.height/2+direction*r*Math.sin(angle));
}

class ChartPlan {
    readonly title: string;
    readonly states: State[] = [];
    readonly byId = new Map<string, State[]>();
    readonly table: Sheet[] = [];
    readonly bubbles: Sheet[] = [];
    readonly diagnostics: string[] = [];
    readonly pairs: Manifest['pairs'] = {};

    constructor(readonly chart: JsonObject) {
        this.title = text(chart.name || 'Statechart');
        this.index(chart, []);
    }

    private sheet(view: View, title: string): Sheet {
        const sheets = view === 'TABULAR' ? this.table : this.bubbles;
        const key = (view === 'TABULAR' ? 'T-' : 'B-') + pad(sheets.length+1);
        const sheet: Sheet = {key, view, title, marks: [], counts: {outgoing: 0, incoming: 0}};
        sheets.push(sheet);
        return sheet;
    }

    private index(node: JsonObject, scope: string[]): Sheet | undefined {
        const members = children(node);
        if (!members.length) return scope.length ? undefined : this.sheet('BUBBLE', this.title + ' · Overview');
        const authored = members.some(([, child]) => Object.keys(child.other_attributes || {}).length ||
            (child.transition || []).some((transition: JsonObject) => own(transition.other_attributes || {}, DRAWING)));
        const pageSize = authored ? Math.max(8, members.length) : 8;
        const pages: Sheet[] = [];
        const indices: Partial<Record<StateKind, number>> = {};
        const currentLevel = members.map(([kind, raw], i) => {
            if (i % pageSize === 0) {
                const heading = this.title + ' · ' + (scope.length ? scope.join(' / ') : 'Overview');
                pages.push(this.sheet('BUBBLE', heading + (pages.length ? ' · ' + (pages.length+1) : '')));
            }
            const ordinal = indices[kind] || 0;
            indices[kind] = ordinal+1;
            const path = [...scope, raw.id || '@' + kind + ':' + ordinal];
            const within = i % pageSize;
            const origin = point(258+(within%3)*244, 74+Math.floor(within/3)*160);
            const axes: Axis[] = [], saved: State['authored'] = {};
            for (const axis of AXES) {
                try {
                    const {authored} = coordinates(raw.other_attributes || {}, axis);
                    if (authored !== undefined) {
                        saved[axis] = authored;
                        origin[axis] = Number(authored);
                    }
                    axes.push(axis);
                } catch (error) {
                    this.diagnostics.push(path.join(' / ') + ': ' + error.message);
                }
            }
            const state = {raw, key: 'S' + pad(this.states.length+1, 4), scope: path, kind, origin, axes,
                authored: saved, bubble: pages[pages.length-1]};
            this.states.push(state);
            if (raw.id) this.byId.set(raw.id, [...(this.byId.get(raw.id) || []), state]);
            return state as State;
        });
        for (const state of currentLevel) state.detail = this.index(state.raw, state.scope);
        return pages[0];
    }

    private target(state: State, id: string): State | undefined {
        const matches = this.byId.get(id) || [];
        if (matches.length === 1) return matches[0];
        this.diagnostics.push(title(state) + ': target ' + JSON.stringify(id) + ' is missing or ambiguous.');
    }

    private rows(): Row[] {
        const rows: Row[] = [];
        for (const state of this.states) {
            const name = text(title(state));
            const [x, y] = AXES.map((axis) => state.axes.includes(axis) ? state.authored[axis] ?? String(state.origin[axis]) : '');
            rows.push({key: state.key, text: [state.key, name, x, y,
                state.kind[0].toUpperCase() + state.kind.slice(1), '', ''], state});
            for (const [ordinal, transition] of (state.raw.transition || []).entries()) {
                const key = 'T-' + state.key + '-' + pad(ordinal+1);
                const targets = transition.target || [];
                rows.push({key, text: [key, name + ' · ' + (ordinal+1), '', '', event(transition),
                    text(transition.cond || ''), targets.length ? text(targets.join(', ')) : 'Stays in source'],
                branch: {state, ordinal, targets}});
            }
            for (const [index, invocation] of (state.raw.invoke || []).entries()) {
                const key = 'I-' + state.key + '-' + pad(index+1);
                rows.push({key, text: [key, name, '', '', 'Invoke', '', fallbackInvoke(invocation)]});
            }
        }
        return rows;
    }

    buildTables(): void {
        const rows = this.rows();
        const {value: saved} = jsonAttribute(this.chart, TABLE, {version: 1, tables: {}});
        const pending: {sheet: Sheet; row: Row}[] = [];
        for (let start = 0; start < Math.max(1, rows.length); start += 12) {
            const sheet = this.sheet('TABULAR', this.title + ' · Transition table ' + (this.table.length+1));
            const values = new Map([['ID', ['ID', 'State / source', 'X', 'Y', 'Event / kind', 'Guard', 'Target / invoke']]]);
            const coordinateCells = [], captions = {};
            for (const row of rows.slice(start, start+12)) {
                values.set(row.key, row.text);
                if (row.state) {
                    row.state.tabular = sheet;
                    for (const axis of row.state.axes) {
                        const column = AXES.indexOf(axis)+2;
                        coordinateCells.push({row: row.key, column, axis, state: row.state.scope, baseline: row.text[column]});
                    }
                }
                if (row.branch) pending.push({sheet, row});
            }
            const coordinateKeys = new Set(coordinateCells.map((cell) => cell.row + '/' + cell.column));
            for (const [key, cells] of values) {
                captions[key] = Object.fromEntries(cells.map((value, i) => [i, value])
                    .filter(([i]) => i && !coordinateKeys.has(key + '/' + i)));
            }
            const defaults = {origin: point(0, 0), column_widths: TABLE_WIDTH, row_order: [...values.keys()],
                row_heights: Object.fromEntries([...values.keys()].map((key) => [key, key === 'ID' ? 34 : 44]))};
            let layout = defaults;
            try {
                const old = {...defaults, ...saved.tables[sheet.key]};
                const widths = old.column_widths.map(number);
                const heights = Object.fromEntries(Object.entries(old.row_heights).map(([key, value]) => [key, number(value)]));
                const order = old.row_order;
                if (widths.length !== TABLE_WIDTH.length || order.length !== values.size ||
                    new Set(order).size !== values.size || order.some((key: string) => !values.has(key) || !own(heights, key)) ||
                    Object.keys(heights).length !== values.size || Math.min(...widths, ...Object.values(heights)) <= 0) {
                    throw new Error('Saved table layout does not match the rendered rows and columns.');
                }
                layout = {origin: pointAt(old.origin), column_widths: widths, row_order: order, row_heights: heights};
            } catch (error) {
                this.diagnostics.push(sheet.key + ': ' + error.message);
            }
            const width = layout.column_widths.reduce((sum, item) => sum+item, 0);
            const height = Object.values(layout.row_heights).reduce((sum, item) => sum+item, 0);
            sheet.marks.push({key: 'GRID-' + sheet.key, style: 'table', role: 'TABLE', host: {table: sheet.key},
                rect: box(layout.origin, width, height), rows: values,
                observation: {kind: 'table', values: layout, coordinate_cells: coordinateCells, captions}});
        }
        for (const {sheet, row} of pending) {
            const {state, ordinal, targets} = row.branch;
            for (const [index, id] of targets.entries()) {
                const target = this.target(state, id);
                if (target && target.tabular !== sheet) this.pair(sheet, target.tabular, state, ordinal, index, target, {row: row.key});
            }
        }
    }

    buildBubbles(): void {
        for (const state of this.states) {
            for (const [ordinal, transition] of (state.raw.transition || []).entries()) this.branch(state, ordinal, transition);
            for (const [index, invocation] of (state.raw.invoke || []).entries()) {
                this.caption(state.bubble, 'INVOKE-' + state.key + '-' + (index+1), {state: state.scope, invoke: index+1},
                    'Invoke · ' + fallbackInvoke(invocation), point(state.origin.x, state.origin.y+STATE[1]+39+20*index));
            }
        }
        for (const state of this.states) {
            const caption = text(state.scope[state.scope.length-1]);
            state.bubble.marks.push({key: state.key, style: state.kind, role: 'STATE', host: {state: state.scope},
                rect: box(state.origin, STATE[0], STATE[1]), caption,
                observation: observed('state', state.origin, STATE, caption, {axes: state.axes}), link: state.detail});
        }
    }

    private caption(sheet: Sheet, key: string, host: JsonObject, caption: string, origin: Point, seed?: JsonObject) {
        sheet.marks.push({key, style: 'caption', role: 'LABEL', host, rect: box(origin, 220, 22), caption,
            observation: {...observed(seed ? 'label' : 'caption', origin, [220, 22], caption), ...(seed && {seed})}});
    }

    private branch(state: State, ordinal: number, transition: JsonObject): void {
        const targets: string[] = transition.target || [];
        const {x, y} = state.origin;
        if (!targets.length) {
            this.caption(state.bubble, 'STAY-' + state.key + '-' + ordinal, {state: state.scope, transition: ordinal},
                event(transition) + ' · stays', point(x, y+STATE[1]+ordinal*18));
            return;
        }
        let drawings = new Map<string, JsonObject>();
        try {
            const {value} = jsonAttribute(transition, DRAWING, {version: 1, branches: []});
            drawings = new Map(value.branches.map((branch: JsonObject) => [branch.target, branch]));
            if (drawings.size !== value.branches.length) throw new Error('Duplicate authored drawing branch.');
        } catch (error) {
            this.diagnostics.push(title(state) + ', transition ' + (ordinal+1) + ': ' + error.message);
            drawings.clear();
        }
        for (const [index, id] of targets.entries()) {
            const target = this.target(state, id);
            if (!target) {
                this.caption(state.bubble, 'MISSING-' + state.key + '-' + ordinal + '-' + index, {state: state.scope},
                    event(transition) + ' → ' + text(id), point(x, y+STATE[1]+ordinal*18));
                continue;
            }
            const authored = drawings.get(id) || {};
            const host = {source: state.scope, transition: ordinal, target: index, target_id: id};
            const editable = targets.filter((item) => item === id).length === 1;
            const label = event(transition) + (transition.cond ? ' [' + text(transition.cond) + ']' : '');
            if (state.bubble === target.bubble) {
                this.branchPart(state, state.bubble, {...host, direction: 'local'}, {local: owner(state)},
                    authored.local || {}, routeBetween(state, target), label, editable);
            } else {
                const sheets = {outgoing: owner(state), incoming: owner(target)};
                const [outgoing, incoming] = this.pair(state.bubble, target.bubble, state, ordinal, index, target,
                    {authored, sheets, editable});
                this.branchPart(state, state.bubble, {...host, direction: 'outgoing'}, sheets, authored.outgoing || {},
                    route(point(x+STATE[0], y+STATE[1]/2), tagAnchor(outgoing, false)), label, editable);
                this.branchPart(state, target.bubble, {...host, direction: 'incoming'}, sheets, authored.incoming || {},
                    route(tagAnchor(incoming, true), point(target.origin.x, target.origin.y+STATE[1]/2)), '', editable);
            }
        }
    }

    private branchPart(source: State, sheet: Sheet, host: JsonObject, sheets: JsonObject,
        authored: JsonObject, fallback: RawRoute, label: string, editable: boolean): void {
        let path = authored.path || fallback, native: Command[];
        try {
            if (Object.keys(authored).length && authored.sheet !== sheets[host.direction]) {
                throw new Error('The authored drawing uses another sheet.');
            }
            native = commands(path);
        } catch (error) {
            this.diagnostics.push(title(source) + ', transition ' + (host.transition+1) + ': ' + error.message);
            path = fallback;
            native = commands(fallback);
            editable = false;
        }
        const vertices = native.flatMap((command) => Object.values(command.points));
        const left = Math.min(...vertices.map((vertex) => vertex.x)), top = Math.min(...vertices.map((vertex) => vertex.y));
        const right = Math.max(...vertices.map((vertex) => vertex.x)), bottom = Math.max(...vertices.map((vertex) => vertex.y));
        const key = [sheet.key, source.key, host.transition, host.target, host.direction.toUpperCase()].join('-');
        const points = {};
        native.forEach((command, i) => {
            for (const [name, vertex] of Object.entries(command.points)) {
                const property = i ? (i-1) + '.' + name : name;
                points[property + '.x'] = vertex.x;
                points[property + '.y'] = vertex.y;
            }
        });
        sheet.marks.unshift({key: 'ROUTE-' + key, style: 'path', role: 'ROUTE', host,
            rect: [left, top, Math.max(right-left, 1), Math.max(bottom-top, 1)], path: native,
            ...(editable && {observation: {kind: 'route', values: {commands: native.map((command) => command.name), points},
                seed: {sheets, geometry: path}}})});
        if (label) {
            let origin = point((left+right)/2-45, top-24);
            try {
                if (authored.label) origin = pointAt(authored.label);
            } catch (error) {
                this.diagnostics.push(key + ': ' + error.message);
                editable = false;
            }
            this.caption(sheet, 'LABEL-' + key, host, label, origin,
                editable && host.direction === 'outgoing' ? {sheets, geometry: origin} : undefined);
        }
    }

    private pair(leaving: Sheet, arriving: Sheet, source: State, ordinal: number, index: number, target: State,
        {row, authored, sheets, editable = false}: {row?: string; authored?: JsonObject; sheets?: JsonObject; editable?: boolean}): TagGeometry[] {
        const pair = ['PAIR', leaving.view === 'TABULAR' ? 'T' : 'B', source.key, ordinal, index].join('-');
        const keys: [string, string] = ['OUT-' + pair, 'IN-' + pair];
        this.pairs[pair] = keys;
        const geometry: TagGeometry[] = [];
        const host = {source: source.scope, transition: ordinal, target: index, target_id: target.raw.id};
        for (const direction of ['outgoing', 'incoming'] as const) {
            const out = direction === 'outgoing';
            const sheet = out ? leaving : arriving, peer = out ? arriving : leaving;
            const key = keys[out ? 0 : 1];
            const count = sheet.counts[direction]++;
            const lane = Math.floor(count/16), slot = count%16;
            const [width, height] = TAG;
            const [tx, ty, tw] = row ? sheet.marks[0].rect : [0, 0, 0];
            const x = row ? tx+tw+20+(2*lane+(out ? 0 : 1))*(width+8)
                : out ? FRAME[0]-width+lane*(width+8) : -lane*(width+8);
            const y = row ? ty+slot*(height+5) : 20+slot*(height+6);
            let tag = {origin: point(x, y), width, height, rotation: 0};
            let canEdit = editable;
            if (authored?.[direction]?.tag) {
                try {
                    const half = authored[direction], saved = half.tag;
                    if (half.sheet !== sheets[direction]) throw new Error('The authored tag uses another sheet.');
                    tag = {origin: pointAt(saved.origin), width: number(saved.width),
                        height: number(saved.height), rotation: number(saved.rotation)};
                    if (Math.min(tag.width, tag.height) <= 0 || tag.rotation < 0 || tag.rotation >= 360) {
                        throw new Error('Invalid tag dimensions or rotation.');
                    }
                } catch (error) {
                    this.diagnostics.push(key + ': ' + error.message);
                    tag = {origin: point(x, y), width, height, rotation: 0};
                    canEdit = false;
                }
            }
            geometry.push(tag);
            const name = (out ? 'To ' + target.scope[target.scope.length-1] : 'From ' + source.scope[source.scope.length-1]);
            const caption = text(row ? row + ' · ' + name : name);
            const observation = {...observed(canEdit ? 'tag' : 'caption', tag.origin, [tag.width, tag.height],
                caption, {rotation: tag.rotation}), ...(canEdit && {seed: {sheets, geometry: tag}})};
            sheet.marks.push({key, style: 'tag', role: out ? 'OUTPUT' : 'INPUT', host: {...host, direction},
                rect: box(tag.origin, tag.width, tag.height), caption, observation, link: peer, pair});
        }
        return geometry;
    }
}

function drawSheet(slide: any, sheet: Sheet, slideNumbers: Map<Sheet, number>, pptx: any): void {
    const margin = 50, top = 80;
    const [x0, y0] = [Math.min(0, ...sheet.marks.map((mark) => mark.rect[0])),
        Math.min(0, ...sheet.marks.map((mark) => mark.rect[1]))];
    const [x1, y1] = [Math.max(FRAME[0], ...sheet.marks.map(({rect}) => rect[0]+rect[2])),
        Math.max(FRAME[1], ...sheet.marks.map(({rect}) => rect[1]+rect[3]))];
    const scale = Math.min(1, (PAGE[0]-2*margin)/(x1-x0), (PAGE[1]-top-20)/(y1-y0));
    const options = (rect: Rect) => ({x: (margin+(rect[0]-x0)*scale)/96, y: (top+(rect[1]-y0)*scale)/96,
        w: rect[2]*scale/96, h: rect[3]*scale/96});
    slide.addText(sheet.title, {x: margin/96, y: .25, w: (PAGE[0]-2*margin)/96, h: .45, margin: 0,
        fontSize: 20, bold: true, color: '172F48'});
    for (const mark of sheet.marks) {
        const layout = {...options(mark.rect), objectName: mark.key};
        switch (mark.style) {
            case 'frame':
                slide.addShape(pptx.ShapeType.rect, {...layout,
                    fill: {color: 'FFFFFF', transparency: 100}, line: {color: 'FFFFFF', transparency: 100}});
                break;
            case 'table': {
                const {values} = mark.observation;
                const rows = values.row_order.map((key: string) => mark.rows.get(key).map((cell, column) =>
                    ({text: cell, options: {fill: {color: column === 0 ? 'E6F1FB' : 'F0F6FA'}}})));
                slide.addTable(rows, {...layout, autoPage: false, margin: 0.03, fontSize: Math.max(6, 11*scale),
                    color: '172F48', colW: values.column_widths.map((n: number) => n*scale/96),
                    rowH: values.row_order.map((key: string) => values.row_heights[key]*scale/96)});
                break;
            }
            case 'path': {
                const [left, y] = mark.rect;
                const q = (point: Point) => ({x: (point.x-left)*scale/96, y: (point.y-y)*scale/96});
                const points = mark.path.map(({name, points}) => {
                    if (name === 'moveTo') return q(points.start);
                    if (name === 'lnTo') return q(points.end);
                    const first = q(points.first), second = q(points.second);
                    return {...q(points.end), curve: {type: 'cubic', x1: first.x, y1: first.y, x2: second.x, y2: second.y}};
                });
                slide.addShape(pptx.ShapeType.custGeom, {...layout, points, line: {color: '486980', width: 1.25, endArrowType: 'triangle'},
                    fill: {color: 'FFFFFF', transparency: 100}});
                break;
            }
            default: {
                const form = mark.style === 'tag' ? pptx.ShapeType.homePlate
                    : mark.style === 'final' || mark.style === 'history' ? pptx.ShapeType.ellipse : pptx.ShapeType.roundRect;
                const body = mark.style !== 'caption';
                slide.addText(mark.caption, {...layout, fontSize: Math.max(6, (body ? 14 : 11)*scale),
                    margin: 0.02, color: '172F48', align: body ? 'center' : 'left', valign: 'mid',
                    ...(body && {shape: form, fill: {color: COLORS[mark.style]}, line: {color: '37586F', width: 0.8}}),
                    ...(mark.link && {hyperlink: {slide: slideNumbers.get(mark.link)}}),
                    rotate: mark.observation?.values.rotation || 0});
            }
        }
    }
}

export interface PowerPointExport {
    data: Buffer;
    baseline: Baseline;
    diagnostics: string[];
}

/** Export original SCJSON bytes together with native editable PowerPoint shapes. */
export async function exportPowerPoint(payload: Buffer, view: ViewMode): Promise<PowerPointExport> {
    need(own(VIEW_NAMES, view), 'unsupported-view', 'Choose tabular, bubble, or both.');
    need(payload.length <= MAX_EXPANDED, 'baseline-size');
    const chart = jsonObject(payload);
    // Validate chart and executable shape via the existing converter without rewriting the carrier bytes.
    const {jsonToXml} = require('./converters.js');
    const validation = jsonToXml(payload.toString('utf8'));
    need(validation.valid, 'invalid-chart', JSON.stringify(validation.errors));
    const model = new ChartPlan(chart);
    if (view !== 'bubble') model.buildTables();
    if (view !== 'tabular') model.buildBubbles();
    const sheets = view === 'tabular' ? model.table : [...model.table, ...model.bubbles];

    const PptxGen = optionalModule('pptxgenjs');
    const deck = new PptxGen();
    deck.defineLayout({name: 'SCJSON', width: PAGE[0]/96, height: PAGE[1]/96});
    deck.layout = 'SCJSON';
    deck.title = model.title;
    const chartId = 'CHART';
    const objects: Record<string, Descriptor> = {};
    const observations: Record<string, JsonObject> = {};
    const slides = sheets.map(() => deck.addSlide());
    const slideNumbers = new Map(sheets.map((sheet, i) => [sheet, i+1]));
    for (const [index, sheet] of sheets.entries()) {
        sheet.marks.unshift({key: 'FRAME-' + sheet.key, style: 'frame', role: 'FRAME',
            host: {frame: sheet.key}, rect: [0, 0, FRAME[0], FRAME[1]], observation: {kind: 'frame', dimensions: FRAME}});
        for (const mark of sheet.marks) {
            need(!own(objects, mark.key), 'duplicate-object', mark.key);
            objects[mark.key] = {chart: chartId, host: mark.host, view: sheet.view, sheet: sheet.key, role: mark.role,
                ...(mark.pair && {pair: mark.pair})};
            if (mark.observation) observations[mark.key] = mark.observation;
        }
        drawSheet(slides[index], sheet, slideNumbers, deck);
    }
    const manifest: Manifest = {version: 1, instance: randomUUID().toUpperCase(), scope: 'complete',
        views: Array.from(VIEW_NAMES[view]), roots: [chartId], charts: [
            {id: chartId, encoding: 'base64', digest: digest(payload), scjson: payload.toString('base64')},
        ], positions: {observations}, objects, pairs: model.pairs};
    const baseline = new Baseline(Buffer.from(JSON.stringify(manifest), 'utf8'));
    const data = await tagAndAttach(await deck.write({outputType: 'nodebuffer'}), baseline);
    return {data, baseline, diagnostics: [...new Set(model.diagnostics)]};
}
