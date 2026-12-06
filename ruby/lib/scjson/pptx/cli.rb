# frozen_string_literal: true

# Part of the scjson project. Licensed under the BSD 1-Clause License.

require 'fileutils'
require 'optparse'
require 'tempfile'
require_relative 'package'

module Scjson
  module Pptx
    def self.read(path, maximum = LIMIT)
      data = File.open(path, 'rb') { |file| file.read(maximum + 1) || ''.b }
      raise Error.new('file-size', path) if data.bytesize > maximum

      data
    end

    def self.write(path, bytes)
      return unless path

      Tempfile.create('.scjson-pptx-', File.dirname(File.expand_path(path)), binmode: true) do |file|
        file.write(bytes)
        file.close
        File.rename(file.path, path)
      end
    end

    def self.distinct_paths(inputs, outputs)
      seen = inputs.compact.map { |name| File.realpath(name) }
      outputs.compact.each do |name|
        path = if File.exist?(name)
                 File.realpath(name)
               else
                 File.join(File.realpath(File.dirname(name)), File.basename(name))
               end
        raise Error, 'Input and output paths must be distinct' if seen.include?(path)

        seen << path
      end
    end

    def self.cli(args)
      action = args.shift
      unless %w[import export].include?(action)
        puts 'Usage: scjson pptx <import|export> [options] INPUT'
        return action.nil? || %w[-h --help].include?(action) ? 0 : 1
      end

      options = { accept: [], select: [], view: 'both' }
      parser = OptionParser.new do |opts|
        opts.banner = "Usage: scjson pptx #{action} INPUT [options]"
        opts.on('-o PATH', '--output PATH') { |value| options[:output] = value }
        if action == 'export'
          opts.on('--view VIEW', %w[tabular bubble both]) { |value| options[:view] = value }
          opts.on('--baseline-out PATH') { |value| options[:baseline_out] = value }
        else
          opts.on('--review PATH') { |value| options[:review] = value }
          opts.on('--baseline PATH') { |value| options[:baseline] = value }
          opts.on('--select KEY') { |value| options[:select] << value }
          opts.on('--current PATH') { |value| options[:current] = value }
          opts.on('--accept INDEX', Integer) { |value| options[:accept] << value }
          opts.on('--accept-all') { options[:accept_all] = true }
        end
        opts.on('-h', '--help') { puts opts; return 0 }
      end
      parser.parse!(args)
      raise Error, 'Expected a single input file' unless args.length == 1

      action == 'export' ? export_file(args.first, options) : import_file(args.first, options)
      0
    rescue Error, OptionParser::ParseError, ArgumentError, SystemCallError, JSON::ParserError => e
      warn e.message
      1
    end

    def self.export_file(input, options)
      require_relative 'render'

      raise Error, 'Export requires --output' unless options[:output]

      distinct_paths([input], options.values_at(:output, :baseline_out))
      deck, payload = Render.new(read(input), options[:view]).export
      write(options[:output], deck)
      write(options[:baseline_out], payload)
    end

    def self.import_file(input, options)
      require_relative 'layout'

      output, review = options.values_at(:output, :review)
      accept = options[:accept]
      accept_all = options[:accept_all]
      raise Error, 'Choose --output or --review' unless output || review
      raise Error, 'Choose --accept or --accept-all' if accept_all && !accept.empty?
      if (accept_all || !accept.empty?) && !output
        raise Error, 'Accepting changes requires --output'
      end
      raise Error, 'Change indices start at 1' if accept.any? { |index| index < 1 }

      distinct_paths([input, options[:baseline], options[:current]], [output, review])
      baseline = Baseline.new(read(options[:baseline], EXPANDED_LIMIT)) if options[:baseline]
      selection = options[:select] unless options[:select].empty?
      report = Package.inspect(read(input), supplied: baseline, selection: selection)
      if !report.attached && !options[:current]
        raise Error, 'fragment-current-required'
      end

      roots = report.baseline.manifest['roots']
      raise Error, 'The CLI requires a single root chart' unless roots.length == 1

      original = report.baseline.charts.fetch(roots.first)
      current = options[:current] ? read(options[:current]) : original
      layout = Layout.new(report, roots.first, Pptx.json(original), Pptx.json(current))
      result = layout.review
      if accept.any? { |index| index > result['changes'].length }
        raise Error, 'The selected change is absent from this review'
      end
      write(review, JSON.pretty_generate(result) + "\n")
      chosen = accept_all ? result['changes'].map { |entry| entry['id'] } : accept.uniq
      bytes = chosen.empty? ? current : JSON.pretty_generate(layout.apply(chosen)) + "\n"
      write(output, bytes)
      result['diagnostics'].each { |diagnostic| warn diagnostic }
    end
  end
end
