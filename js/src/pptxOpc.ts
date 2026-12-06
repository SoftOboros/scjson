/**
 * OPC archive and XML primitives for the editable PowerPoint interchange.
 * Agent Name: js-pptx-opc
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
import { createHash } from 'node:crypto';
import { posix } from 'node:path';
import { TextDecoder } from 'node:util';
import { XMLParser, XMLValidator } from 'fast-xml-parser';

export const P = 'http://schemas.openxmlformats.org/presentationml/2006/main';
export const A = 'http://schemas.openxmlformats.org/drawingml/2006/main';
export const R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
export const PK = 'http://schemas.openxmlformats.org/package/2006/relationships';
export const CT = 'http://schemas.openxmlformats.org/package/2006/content-types';
export const DS = 'http://schemas.openxmlformats.org/officeDocument/2006/customXml';
export const BASELINE = 'urn:scjson:pptx:baseline:1';
export const MAX_FILE = 32 * 1024 ** 2;
export const MAX_EXPANDED = 128 * 1024 ** 2;
const MAX_ENTRIES = 4096;

export class PackageError extends Error {
    constructor(public readonly code: string, detail = '') {
        super(detail ? code + ': ' + detail : code);
        this.name = 'PackageError';
    }
}

export function need(condition: unknown, code: string, detail?: string): asserts condition {
    if (!condition) throw new PackageError(code, detail);
}

export function digest(bytes: Uint8Array): string {
    return createHash('sha256').update(bytes).digest('hex').toUpperCase();
}

export function utf8(bytes: Uint8Array): string {
    return new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(bytes);
}

export type JsonObject = Record<string, any>;

export function isObject(value: unknown): value is JsonObject {
    return value !== null && typeof value === 'object' && !Array.isArray(value);
}

export function own(object: JsonObject, key: string): boolean {
    return Object.prototype.hasOwnProperty.call(object, key);
}

/** Parse an object and reject duplicate keys before using it as identity evidence. */
export function jsonObject(bytes: Uint8Array): JsonObject {
    const text = utf8(bytes);
    const parsed: unknown = JSON.parse(text, (_key, value) => {
        if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('Nonfinite JSON number.');
        return value;
    });
    if (!isObject(parsed)) throw new Error('Expected a JSON object.');
    let position = 0;
    function skipSpace(): void {
        while (position < text.length && /\s/u.test(text[position])) position++;
    }
    function stringToken(): string {
        const start = position++;
        while (text[position] !== '"') {
            if (text[position] === '\\') position++;
            position++;
        }
        return JSON.parse(text.slice(start, ++position));
    }
    function verify(depth: number): void {
        if (depth > 256) throw new Error('JSON nesting exceeds 256.');
        skipSpace();
        const first = text[position];
        if (first === '"') {
            stringToken();
        } else if (first === '{' || first === '[') {
            const keys = new Set<string>();
            const close = first === '{' ? '}' : ']';
            position++;
            skipSpace();
            while (text[position] !== close) {
                if (first === '{') {
                    const key = stringToken();
                    if (keys.has(key)) throw new Error('Duplicate JSON key: ' + key);
                    keys.add(key);
                    skipSpace();
                    position++; // Colon. JSON.parse already validated the grammar.
                }
                verify(depth + 1);
                skipSpace();
                if (text[position] === ',') {
                    position++;
                    skipSpace();
                }
            }
            position++;
        } else {
            while (position < text.length && !/[\s,\]}]/u.test(text[position])) position++;
        }
    }
    verify(0);
    return parsed;
}

export function base64(value: string): Buffer {
    if (!/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/u.test(value)) {
        throw new Error('Invalid base64.');
    }
    return Buffer.from(value, 'base64');
}

const crcTable = Uint32Array.from({length: 256}, (_value, item) => {
    for (let bit = 0; bit < 8; bit++) item = (item >>> 1) ^ ((item & 1) ? 0xedb88320 : 0);
    return item;
});

function crc32(bytes: Uint8Array): number {
    let result = 0xffffffff;
    for (const byte of bytes) result = crcTable[(result ^ byte) & 0xff] ^ (result >>> 8);
    return (result ^ 0xffffffff) >>> 0;
}

/** Load a native PPTX module only on the explicit conversion surface. */
export function optionalModule(name: string): any {
    try {
        return require(name);
    } catch (error) {
        if (error?.code === 'MODULE_NOT_FOUND' && error.message.startsWith("Cannot find module '" + name + "'")) {
            throw new PackageError('pptx-dependency', 'Install scjson with optional dependencies: ' + name);
        }
        throw error;
    }
}

interface ZipEntry {
    fileName: string;
    uncompressedSize: number;
    generalPurposeBitFlag: number;
    crc32: number;
}

/** Admit the whole central directory before expanding any OOXML part. */
export async function readArchive(data: Uint8Array): Promise<Map<string, Buffer>> {
    need(data.byteLength <= MAX_FILE, 'package-size');
    const yauzl = optionalModule('yauzl');
    let zip: any;
    try {
        zip = await new Promise((resolve, reject) => yauzl.fromBuffer(Buffer.from(data),
            {lazyEntries: true, autoClose: false, validateEntrySizes: true, strictFileNames: true},
            (error: Error | null, file: unknown) => error ? reject(error) : resolve(file)));
        need(zip.entryCount <= MAX_ENTRIES, 'package-parts');
        const entries = await new Promise<ZipEntry[]>((resolve, reject) => {
            const entries: ZipEntry[] = [];
            const names = new Set<string>();
            let expanded = 0;
            const failed = (error: Error) => {
                zip.off('entry', next);
                zip.off('end', ended);
                reject(error);
            };
            const ended = () => {
                zip.off('error', failed);
                resolve(entries);
            };
            const next = (entry: ZipEntry) => {
                try {
                    const folded = entry.fileName.toLowerCase();
                    expanded += entry.uncompressedSize;
                    need(!names.has(folded) && expanded <= MAX_EXPANDED, 'package-parts');
                    names.add(folded);
                    need(!(entry.generalPurposeBitFlag & 1), 'encrypted-package');
                    if (!entry.fileName.endsWith('/')) entries.push(entry);
                    zip.readEntry();
                } catch (error) {
                    failed(error);
                }
            };
            zip.once('error', failed);
            zip.once('end', ended);
            zip.on('entry', next);
            zip.readEntry();
        });
        const files = new Map<string, Buffer>();
        for (const entry of entries) {
            const bytes = await new Promise<Buffer>((resolve, reject) => zip.openReadStream(entry,
                (error: Error | null, stream: NodeJS.ReadableStream) => {
                    if (error) { reject(error); return; }
                    const chunks: Buffer[] = [];
                    stream.on('data', (chunk: Buffer) => chunks.push(chunk));
                    stream.once('error', reject);
                    stream.once('end', () => resolve(Buffer.concat(chunks)));
                }));
            need(crc32(bytes) === entry.crc32 >>> 0, 'invalid-package', 'ZIP checksum mismatch: ' + entry.fileName);
            files.set(entry.fileName, bytes);
        }
        return files;
    } catch (error) {
        if (error instanceof PackageError) throw error;
        throw new PackageError('invalid-package', error.message);
    } finally {
        zip?.close();
    }
}

/** Assemble native OPC archive parts without imposing a file-system layout. */
export async function writeArchive(files: Map<string, Buffer>): Promise<Buffer> {
    const expanded = [...files.values()].reduce((total, part) => total+part.length, 0);
    need(files.size <= MAX_ENTRIES && expanded <= MAX_EXPANDED, 'package-parts');
    const yazl = optionalModule('yazl');
    const zip = new yazl.ZipFile();
    const bytes = await new Promise<Buffer>((resolve, reject) => {
        const chunks: Buffer[] = [];
        zip.on('error', reject);
        zip.outputStream.on('error', reject);
        zip.outputStream.on('data', (chunk: Buffer) => chunks.push(chunk));
        zip.outputStream.on('end', () => resolve(Buffer.concat(chunks)));
        for (const [path, data] of files) zip.addBuffer(data, path);
        zip.end();
    });
    need(bytes.length <= MAX_FILE, 'package-size');
    return bytes;
}


export function escapeXml(text: string): string {
    return text.replace(/[&<>"']/gu, (char) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;'}[char]));
}

const parser = new XMLParser({preserveOrder: true, ignoreAttributes: false, attributeNamePrefix: '',
    trimValues: false, parseAttributeValue: false, parseTagValue: false});

const splitName = (name: string): [string, string] => {
    const colon = name.indexOf(':');
    return colon === -1 ? ['', name] : [name.slice(0, colon), name.slice(colon + 1)];
};

/** Namespace-aware nodes for the OOXML parts read and amended by the converter. */
export class XmlNode {
    readonly children: XmlNode[] = [];
    readonly content: (XmlNode | string)[] = [];
    readonly namespace: string;
    readonly name: string;
    readonly prefixes: Record<string, string>;

    constructor(readonly qualified: string, readonly attributes: Record<string, string>, readonly parent?: XmlNode) {
        this.prefixes = Object.assign(Object.create(null), parent?.prefixes, {xml: 'http://www.w3.org/XML/1998/namespace'});
        for (const [key, value] of Object.entries(attributes)) {
            if (key === 'xmlns') this.prefixes[''] = value;
            if (key.startsWith('xmlns:')) this.prefixes[key.slice(6)] = value;
        }
        const [prefix, name] = splitName(qualified);
        this.namespace = this.prefixes[prefix] || '';
        this.name = name;
        need(!prefix || this.namespace, 'invalid-package', 'Undeclared XML namespace ' + prefix);
    }
    is(namespace: string, name: string): boolean { return this.namespace === namespace && this.name === name; }
    get(name: string, namespace?: string): string | undefined {
        if (!namespace) return this.attributes[name];
        for (const [key, value] of Object.entries(this.attributes)) {
            const [prefix, local] = splitName(key);
            if (prefix && local === name && this.prefixes[prefix] === namespace) return value;
        }
    }
    childrenAt(namespace: string, name: string): XmlNode[] {
        return this.children.filter((node) => node.is(namespace, name));
    }
    first(namespace: string, name: string): XmlNode | undefined {
        return this.children.find((node) => node.is(namespace, name));
    }
    *walk(namespace: string, name: string): IterableIterator<XmlNode> {
        if (this.is(namespace, name)) yield this;
        for (const child of this.children) yield* child.walk(namespace, name);
    }
    get text(): string { return this.content.filter((item) => typeof item === 'string').join(''); }
    add(qualified: string, attributes: Record<string, string> = {}, before?: XmlNode): XmlNode {
        const child = new XmlNode(qualified, attributes, this);
        this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, child);
        this.content.splice(before ? this.content.indexOf(before) : this.content.length, 0, child);
        return child;
    }
    prefixFor(uri: string, suggested: string): string {
        for (const [prefix, namespace] of Object.entries(this.prefixes)) {
            if (namespace === uri && prefix) return prefix + ':';
        }
        let prefix = suggested;
        while (own(this.prefixes, prefix)) prefix += 'x';
        this.attributes['xmlns:' + prefix] = uri;
        this.prefixes[prefix] = uri;
        return prefix + ':';
    }
    toXml(): string {
        let xml = '<' + this.qualified;
        for (const [key, value] of Object.entries(this.attributes)) xml += ' ' + key + '="' + escapeXml(value) + '"';
        if (!this.content.length) return xml + '/>';
        return xml + '>' + this.content.map((item) => typeof item === 'string' ? escapeXml(item) : item.toXml()).join('')
            + '</' + this.qualified + '>';
    }
}

export function parseXml(data: Uint8Array): XmlNode {
    const source = utf8(data);
    need(!/<!DOCTYPE|<!ENTITY/iu.test(source), 'document-type');
    const valid = XMLValidator.validate(source);
    need(valid === true, 'invalid-package', valid === true ? '' : valid.err.msg);
    const nodes = (parser.parse(source) as JsonObject[]).filter((node) => !own(node, '?xml') && !own(node, '#text'));
    need(nodes.length === 1, 'invalid-package', 'Expected one XML root.');
    function convert(node: JsonObject, parent?: XmlNode, depth = 0): XmlNode {
        need(depth <= 256, 'invalid-package', 'XML nesting exceeds 256.');
        const tag = Object.keys(node).find((key) => key !== ':@');
        need(tag && !tag.startsWith('?'), 'invalid-package', 'Unexpected XML node.');
        const record = new XmlNode(tag, Object.assign(Object.create(null), node[':@']), parent);
        for (const value of node[tag] as JsonObject[]) {
            if (own(value, '#text')) record.content.push(String(value['#text']));
            else {
                const child = convert(value, record, depth + 1);
                record.children.push(child);
                record.content.push(child);
            }
        }
        return record;
    }
    return convert(nodes[0]);
}

export function xmlBytes(root: XmlNode | string): Buffer {
    return Buffer.from('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' +
        (typeof root === 'string' ? root : root.toXml()), 'utf8');
}

export function relationPart(part: string): string {
    return posix.join(posix.dirname(part), '_rels', posix.basename(part) + '.rels');
}

export function relationTarget(part: string, target: string): string {
    let path: string;
    try {
        path = decodeURIComponent(target);
    } catch {
        throw new PackageError('invalid-relationship-target', target);
    }
    need(path && !/^(?:[a-z][a-z\d+.-]*:|\/\/)/iu.test(path) && !/[\\?#\x00-\x1f]/u.test(path),
        'invalid-relationship-target', target);
    const normalized = posix.normalize(path.startsWith('/') ? path : posix.join(posix.dirname(part), path)).replace(/^\/+/u, '');
    need(normalized && normalized !== '.' && normalized !== '..' && !normalized.startsWith('../'),
        'invalid-relationship-target', target);
    return normalized;
}

export function partBytes(parts: Map<string, Buffer>, part: string): Buffer {
    const data = parts.get(part);
    need(data, 'missing-part', part);
    return data;
}

export function relationships(parts: Map<string, Buffer>, part: string): { root: XmlNode; byId: Map<string, XmlNode> } {
    const path = relationPart(part);
    const root = parts.has(path) ? parseXml(partBytes(parts, path)) : new XmlNode('Relationships', {xmlns: PK});
    need(root.is(PK, 'Relationships'), 'invalid-relationships', path);
    const byId = new Map<string, XmlNode>();
    for (const child of root.childrenAt(PK, 'Relationship')) {
        const id = child.get('Id');
        need(id && !byId.has(id), 'invalid-relationships', path);
        byId.set(id, child);
    }
    return {root, byId};
}

export function related(parts: Map<string, Buffer>, owner: string, rels: Map<string, XmlNode>,
    id: string | undefined, kind: string): string {
    const node = rels.get(id);
    need(node && (node.get('TargetMode') || 'Internal') === 'Internal' && node.get('Type') === R + '/' + kind,
        'invalid-relationship', (owner || '/') + ':' + id);
    const target = relationTarget(owner, node.get('Target'));
    need(parts.has(target), 'missing-part', target);
    return target;
}

export function addRelationship(rels: ReturnType<typeof relationships>, type: string, target: string): string {
    let next = 1;
    while (rels.byId.has('rId' + next)) next++;
    const id = 'rId' + next;
    const prefix = rels.root.qualified.slice(0, rels.root.qualified.length - rels.root.name.length);
    rels.byId.set(id, rels.root.add(prefix + 'Relationship', {Id: id, Type: R + '/' + type, Target: target}));
    return id;
}
