/*
 * Agent Name: java-pptx-cli
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import java.io.IOException;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.stream.IntStream;
import picocli.CommandLine.Command;
import picocli.CommandLine.Model.CommandSpec;
import picocli.CommandLine.Option;
import picocli.CommandLine.Parameters;
import picocli.CommandLine.Spec;

import static com.softobros.PptxPackage.*;

/** Registers the portable PowerPoint import and export commands. */
@Command(name = "pptx", mixinStandardHelpOptions = true, description = "Convert editable PowerPoint decks",
        subcommands = {PptxCommand.Export.class, PptxCommand.Import.class})
final class PptxCommand implements Runnable {
    @Spec private CommandSpec spec;

    /** Print usage when an operation was not selected. */
    @Override
    public void run() {
        spec.commandLine().usage(spec.commandLine().getOut());
    }

    @Command(name = "export", mixinStandardHelpOptions = true, description = "Write an editable PowerPoint deck")
    static final class Export implements Callable<Integer> {
        @Spec private CommandSpec spec;
        @Parameters(index = "0", paramLabel = "INPUT") private Path input;
        @Option(names = {"-o", "--output"}, required = true) private Path output;
        @Option(names = "--view", defaultValue = "both") private String view;
        @Option(names = "--baseline-out") private Path baseline;

        /** Export the deck and optional detached manifest. */
        @Override
        public Integer call() {
            try {
                distinct(new Path[] {input}, output, baseline);
                var deck = PptxWriter.write(read(input, MAX_FILE), view);
                write(output, deck.deck());
                if (baseline != null) {
                    write(baseline, deck.baseline());
                }
                deck.diagnostics().forEach(spec.commandLine().getErr()::println);
                return 0;
            } catch (IOException | IllegalArgumentException e) {
                spec.commandLine().getErr().println("Error: " + e.getMessage());
                return 1;
            }
        }
    }

    @Command(name = "import", mixinStandardHelpOptions = true,
            description = "Recover the chart and preview edited PowerPoint layout")
    static final class Import implements Callable<Integer> {
        @Spec private CommandSpec spec;
        @Parameters(index = "0", paramLabel = "INPUT") private Path input;
        @Option(names = {"-o", "--output"}) private Path output;
        @Option(names = "--review") private Path reviewFile;
        @Option(names = "--baseline") private Path baseline;
        @Option(names = "--current") private Path current;
        @Option(names = "--select") private List<String> selected = new ArrayList<>();
        @Option(names = "--accept") private List<Integer> accepted = new ArrayList<>();
        @Option(names = "--accept-all") private boolean acceptAll;

        /** Recover the admitted chart and apply only explicitly accepted layout observations. */
        @Override
        public Integer call() {
            try {
                return convert();
            } catch (IOException | IllegalArgumentException e) {
                spec.commandLine().getErr().println("Error: " + e.getMessage());
                return 1;
            }
        }

        private int convert() throws IOException {
            if (output == null && (reviewFile == null || acceptAll || !accepted.isEmpty())) {
                throw error("missing-output", "Choose --output or --review. Accepting edits requires --output.");
            }
            if (acceptAll && !accepted.isEmpty()) {
                throw error("invalid-select", "Choose --accept or --accept-all.");
            }
            distinct(new Path[] {input, current, baseline}, output, reviewFile);
            var supplied = baseline == null ? null : new Baseline(read(baseline, MAX_EXPANDED));
            var admission = inspect(input, supplied, selected);
            if (admission.baseline().roots.size() != 1) {
                throw error("invalid-baseline", "The CLI requires one root chart");
            }
            if (!admission.attached() && current == null) {
                throw error("fragment-current-required");
            }
            String root = admission.baseline().roots.get(0);
            if (admission.bindings().values().stream()
                    .anyMatch(binding -> !root.equals(binding.descriptor().path("chart").asText()))) {
                throw error("invalid-baseline", "The CLI requires root chart object bindings");
            }
            byte[] saved = admission.baseline().charts.get(root);
            byte[] present = current == null ? saved : read(current, MAX_EXPANDED);
            var original = parse(saved);
            var result = PptxReview.analyze(admission, original, current == null ? original : parse(present));
            int size = result.changes().size();
            if (accepted.stream().anyMatch(index -> index < 1 || index > size)) {
                throw error("invalid-change-index", "The selected change is absent from this review.");
            }
            var edits = acceptAll ? IntStream.rangeClosed(1, size).boxed().toList() : accepted;
            byte[] payload = edits.isEmpty() ? present : bytes(result.apply(edits));
            if (reviewFile != null) {
                write(reviewFile, bytes(result.report(admission)));
            }
            if (output != null) {
                write(output, payload);
            }
            result.diagnostics().forEach(spec.commandLine().getErr()::println);
            if (size > 0 && edits.isEmpty() && reviewFile == null) {
                spec.commandLine().getErr().println(size + " proposed layout edits. Use --review to inspect them.");
            }
            return 0;
        }
    }

    private static void distinct(Path[] sources, Path... targets) throws IOException {
        var keys = new HashSet<Path>();
        for (Path source : sources) {
            if (source != null) {
                keys.add(source.toRealPath());
            }
        }
        for (Path target : targets) {
            if (target == null) {
                continue;
            }
            Path normalized = target.toAbsolutePath().normalize();
            var resolved = Files.exists(normalized) ? normalized.toRealPath()
                    : normalized.getParent().toRealPath().resolve(normalized.getFileName());
            if (!keys.add(resolved)) {
                throw error("duplicate-path", "Input and output paths must be distinct");
            }
        }
    }

    private static void write(Path path, byte[] data) throws IOException {
        Path target = path.toAbsolutePath().normalize();
        Path scratch = Files.createTempFile(target.getParent(), ".scjson-", ".tmp");
        try {
            Files.write(scratch, data);
            try {
                Files.move(scratch, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(scratch, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } finally {
            Files.deleteIfExists(scratch);
        }
    }
}
