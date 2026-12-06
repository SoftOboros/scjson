/**
 * Node command-line boundary for the editable PowerPoint interchange.
 * Agent Name: js-pptx-cli
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
import fs from 'node:fs';
import path from 'node:path';
import { Command, Option } from 'commander';

function resolvedName(name: string): string {
    const full = path.resolve(name);
    if (fs.existsSync(full)) return fs.realpathSync(full);
    const parent = path.dirname(full);
    return fs.existsSync(parent) ? path.join(fs.realpathSync(parent), path.basename(full)) : full;
}

function distinctPaths(inputs: (string | undefined)[], outputs: (string | undefined)[]): void {
    const key = (name: string) => process.platform === 'win32' ? resolvedName(name).toLowerCase() : resolvedName(name);
    const used = new Set(inputs.filter(Boolean).map(key));
    for (const filename of outputs.filter(Boolean)) {
        if (used.has(key(filename))) throw new Error('Input and output paths must be distinct.');
        used.add(key(filename));
    }
}

function atomicWrite(filename: string, data: Buffer | string): void {
    const target = path.resolve(filename);
    const scratch = fs.mkdtempSync(path.join(path.dirname(target), '.scjson-'));
    const temporary = path.join(scratch, 'output');
    try {
        fs.writeFileSync(temporary, data);
        fs.renameSync(temporary, target);
    } finally {
        // The scratch directory is created by this write and holds only this output.
        if (fs.existsSync(temporary)) fs.unlinkSync(temporary);
        fs.rmdirSync(scratch);
    }
}

function append<T>(value: T, options: T[] = []): T[] {
    return [...options, value];
}

function index(value: string): number {
    const result = Number(value);
    if (!/^\d+$/u.test(value) || !Number.isSafeInteger(result) || result < 1) {
        throw new Error('Select a positive layout change number.');
    }
    return result;
}

function readFile(filename: string, max: number, diagnostic: string): Buffer {
    if (fs.statSync(filename).size > max) throw new Error(diagnostic);
    return fs.readFileSync(filename);
}

/** Register optional commands without loading PPTX dependencies for SCXML conversion. */
export function registerPowerPoint(program: Command): void {
    const pptx = program.command('pptx').description('Export and import portable PowerPoint state charts');
    pptx.command('export')
        .description('Render a canonical SCJSON chart to an editable deck')
        .argument('<source>', 'canonical SCJSON file')
        .addOption(new Option('--view <view>', 'output view').choices(['tabular', 'bubble', 'both']).default('both'))
        .requiredOption('-o, --output <file>', 'output PPTX file')
        .option('--baseline-out <file>', 'write exact export baseline for pasted fragments')
        .action(async (source, options) => {
            const {exportPowerPoint} = await import('./pptxRender.js');
            const {MAX_EXPANDED} = await import('./pptxOpc.js');
            distinctPaths([source], [options.output, options.baselineOut]);
            const result = await exportPowerPoint(readFile(source, MAX_EXPANDED, 'baseline-size'), options.view);
            atomicWrite(options.output, result.data);
            if (options.baselineOut) atomicWrite(options.baselineOut, result.baseline.payload);
            for (const diagnostic of result.diagnostics) console.warn(diagnostic);
        });
    pptx.command('import')
        .description('Recover the chart and preview PowerPoint layout edits')
        .argument('<source>', 'input PPTX file')
        .option('-o, --output <file>', 'write recovered SCJSON')
        .option('--review <file>', 'write layout changes, conflicts, and diagnostics as JSON')
        .option('--accept <number>', 'apply a numbered change from review', (item, saved: number[]) => append(index(item), saved))
        .option('--accept-all', 'apply every eligible change')
        .option('--baseline <file>', 'exact baseline from the original export')
        .option('--select <object>', 'logical object ID to review in a copied fragment', append)
        .option('--current <file>', 'current SCJSON for comparison, required for copied fragments')
        .action(async (source, options) => {
            const {MAX_FILE, MAX_EXPANDED, jsonObject} = await import('./pptxOpc.js');
            const {Baseline, inspectPackage} = await import('./pptxPackage.js');
            const {reviewLayout} = await import('./pptxLayout.js');
            if (!options.output && !options.review) throw new Error('Choose --output or --review.');
            if ((options.accept || options.acceptAll) && !options.output) throw new Error('Accepting edits requires --output.');
            if (options.accept && options.acceptAll) throw new Error('Choose --accept or --accept-all.');
            distinctPaths([source, options.baseline, options.current], [options.output, options.review]);
            const baseline = options.baseline ? new Baseline(readFile(options.baseline, MAX_EXPANDED, 'baseline-size')) : undefined;
            const admitted = await inspectPackage(readFile(source, MAX_FILE, 'package-size'), {baseline, selected: options.select});
            const {roots, views} = admitted.baseline.manifest;
            if (roots.length !== 1) throw new Error('The CLI requires a single root chart.');
            const [root] = roots;
            const current = options.current ? readFile(options.current, MAX_EXPANDED, 'baseline-size') : undefined;
            const result = reviewLayout(admitted, current ? new Map([[root, jsonObject(current)]]) : undefined);
            const accepted: number[] = options.acceptAll ? result.changes.map((_value, n) => n+1) : options.accept || [];
            if (accepted.some((n) => n > result.changes.length)) throw new Error('The selected change is absent from this review.');
            const document = options.output ? result.apply(accepted).get(root) : undefined;
            if (options.review) {
                atomicWrite(options.review, JSON.stringify({
                    views, scope: admitted.scope, changes: result.changes.map((change, n) => ({id: n+1, ...change})),
                    conflicts: result.conflicts, diagnostics: result.diagnostics,
                }, null, 2)+'\n');
            }
            if (options.output) {
                const unchanged = !accepted.length ? current || admitted.charts.get(root) : undefined;
                atomicWrite(options.output, unchanged || JSON.stringify(document, null, 2)+'\n');
            }
            for (const diagnostic of result.diagnostics) console.warn(diagnostic);
            if (result.changes.length && !(options.accept || options.acceptAll || options.review)) {
                console.warn(result.changes.length + ' proposed layout edits. Use --review to inspect them.');
            }
        });
}

/** Run asynchronous native converters through the same shell entry point. */
export function runCli(program: Command, argv: string[]): void {
    program.parseAsync(argv).catch((error) => {
        console.error('Error: ' + (error?.message || String(error)));
        process.exitCode = 1;
    });
}
