# frozen_string_literal: true

# Part of the scjson project. Licensed under the BSD 1-Clause License.

require 'base64'
require 'digest'
require 'json'
require 'stringio'
require 'uri'
require 'zip'
require 'nokogiri'

module Scjson
  module Pptx
    NS = {
      'p' => 'http://schemas.openxmlformats.org/presentationml/2006/main',
      'a' => 'http://schemas.openxmlformats.org/drawingml/2006/main',
      'r' => 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
      'pkg' => 'http://schemas.openxmlformats.org/package/2006/relationships',
      'sc' => 'urn:scjson:pptx:baseline:1'
    }.freeze
    LIMIT = 32 * 1024**2
    EXPANDED_LIMIT = LIMIT * 4
    VIEWS = %w[TABULAR BUBBLE].freeze
    ID = /\A[A-Z0-9][A-Z0-9_.\/:-]*\z/
    UUID = /\A[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}\z/

    class Error < StandardError
      attr_reader :code

      def initialize(code, detail = nil)
        @code = code
        super([code, detail].compact.join(': '))
      end
    end

    class UniqueKeys < Hash
      def []=(key, value)
        raise ArgumentError, "Duplicate JSON key #{key}" if key?(key)

        super
      end
    end

    def self.json(data)
      parsed = JSON.parse(data, object_class: UniqueKeys)
      raise ArgumentError, 'Expected a JSON object' unless parsed.is_a?(Hash)

      # Use ordinary hashes after validating uniqueness.
      JSON.parse(data)
    end

    def self.digest(data)
      Digest::SHA256.hexdigest(data).upcase
    end

    def self.at(node, path)
      node&.at_xpath(path, NS)
    end

    def self.all(node, path)
      node.xpath(path, NS)
    end

    def self.rid(node)
      node.attribute_with_ns('id', NS.fetch('r'))&.value
    end

    class Baseline
      attr_reader :payload, :manifest, :charts, :digest

      def initialize(payload)
        raise Error, 'baseline-size' if payload.bytesize > EXPANDED_LIMIT

        @payload = payload
        @digest = Pptx.digest(payload)
        @manifest = Pptx.json(payload)
        raise Error, 'unsupported-manifest-version' unless @manifest['version'].eql?(1)

        validate
      rescue ArgumentError, JSON::ParserError, KeyError, TypeError, NoMethodError => e
        raise Error.new('invalid-baseline', e.message)
      end

      def tags(key)
        object = manifest['objects'][key]
        raise Error.new('unknown-object', key) unless object

        {
          'SCJSON_INSTANCE' => manifest['instance'],
          'SCJSON_BASELINE' => digest,
          'SCJSON_OBJECT' => key
        }.merge(object.slice('view', 'sheet', 'role', 'pair').transform_keys { |name| "SCJSON_#{name.upcase}" })
      end

      private

      def validate
        views = manifest.fetch('views')
        roots = manifest.fetch('roots')
        scope = manifest.fetch('scope')
        raise ArgumentError, 'Invalid instance' unless UUID.match?(manifest.fetch('instance'))
        raise ArgumentError, 'Invalid views' if views.empty? || views.uniq != views || (views - VIEWS).any?
        raise ArgumentError, 'Invalid scope' unless %w[complete selected].include?(scope)

        @charts = {}
        manifest.fetch('charts').each do |record|
          key = record.fetch('id')
          raise ArgumentError, 'Invalid chart ID' if !key.is_a?(String) || key.empty? || @charts.key?(key)
          raise Error, 'unsupported-baseline-encoding' unless record.fetch('encoding') == 'base64'

          data = Base64.strict_decode64(record.fetch('scjson'))
          raise Error.new('chart-digest-mismatch', key) unless Pptx.digest(data) == record.fetch('digest')

          Pptx.json(data)
          @charts[key] = data
        end
        raise ArgumentError, 'Invalid roots' if roots.empty? || roots.uniq != roots || (roots - charts.keys).any?
        raise ArgumentError, 'Invalid positions' unless manifest.fetch('positions').is_a?(Hash)

        objects = manifest.fetch('objects')
        pairs = manifest.fetch('pairs')
        omitted = manifest.fetch('omitted', [])
        raise ArgumentError, 'Invalid inventory' unless objects.is_a?(Hash) && !objects.empty? && pairs.is_a?(Hash)
        if omitted.uniq != omitted || (omitted - objects.keys).any? || (scope != 'selected' && !omitted.empty?)
          raise ArgumentError, 'Invalid omitted objects'
        end

        objects.each do |key, object|
          unless ID.match?(key) && charts.key?(object.fetch('chart')) && views.include?(object.fetch('view')) &&
                 ID.match?(object.fetch('role')) && ID.match?(object.fetch('sheet')) &&
                 object.fetch('host').is_a?(Hash) && !object.fetch('host').empty?
            raise ArgumentError, "Invalid object locator #{key}"
          end
          pair = object['pair']
          raise ArgumentError, "Undeclared pair on #{key}" if pair && !pairs.fetch(pair).include?(key)
        end

        pairs.each do |key, members|
          raise ArgumentError, "Invalid pair #{key}" unless ID.match?(key) && members.length == 2 && members.uniq == members

          left, right = members.map { |member| objects.fetch(member) }
          unless left.values_at('chart', 'view') == right.values_at('chart', 'view') &&
                 left['sheet'] != right['sheet'] && [left['role'], right['role']].sort == %w[INPUT OUTPUT] &&
                 left['pair'] == key && right['pair'] == key
            raise ArgumentError, "Inconsistent pair #{key}"
          end
        end
      end
    end

    Binding = Struct.new(:slide, :node, keyword_init: true)
    Inspection = Struct.new(:baseline, :scope, :bindings, :attached, keyword_init: true)

    class Package
      def self.inspect(data, supplied: nil, selection: nil)
        raise Error, 'package-size' if data.bytesize > LIMIT
        raise Error, 'empty-selection' if selection&.empty?

        Zip::File.open_buffer(data) do |zip|
          return new(zip).admit(supplied, selection)
        end
      rescue Zip::Error, Nokogiri::XML::SyntaxError, KeyError, ArgumentError, TypeError, URI::InvalidURIError => e
        raise Error.new('invalid-package', e.message)
      end

      def initialize(zip)
        @zip = zip
        entries = zip.entries
        names = entries.map { |entry| entry.name.downcase }
        if entries.length > 4096 || names.uniq != names || entries.sum(&:size) > EXPANDED_LIMIT
          raise Error, 'package-parts'
        end
        raise Error, 'encrypted-package' if entries.any?(&:encrypted?)
      end

      def admit(supplied, selection)
        root_relationships = relationships('')
        roots = root_relationships.select { |_, relation| relation['Type'] == "#{NS['r']}/officeDocument" }.keys
        raise Error, 'missing-presentation' unless roots.length == 1

        part = related('', root_relationships, roots.first, 'officeDocument')
        tree = xml(part)
        root = Pptx.at(tree, '/p:presentation')
        raise Error.new('missing-presentation', part) unless root

        rels = relationships(part)
        attached = attached_baseline(part, root, rels)
        raise Error, 'baseline-digest-mismatch' if attached && supplied && attached.payload != supplied.payload
        raise Error, 'matching-baseline-required' unless attached || (supplied && selection)

        baseline = attached || supplied
        bindings = bind_objects(part, root, rels, baseline)
        manifest = baseline.manifest
        available = manifest['objects'].keys - manifest.fetch('omitted', [])
        requested = selection&.uniq || available
        if (requested - available).any? || (requested.sort != bindings.keys.sort)
          raise Error, 'requested-scope-mismatch'
        end

        Inspection.new(baseline: baseline, scope: selection ? 'selected' : manifest['scope'],
                       bindings: bindings, attached: !attached.nil?)
      end

      private

      def xml(part)
        raw = @zip.read(part)
        root = Nokogiri::XML(raw) { |config| config.strict.nonet }
        raise Error.new('invalid-package', part) if root.internal_subset || root.external_subset

        root
      end

      def relationships(part)
        name = [File.dirname(part), '_rels', "#{File.basename(part)}.rels"].reject { |item| item == '.' }.join('/')
        return {} unless @zip.find_entry(name)

        root = Pptx.at(xml(name), '/pkg:Relationships')
        raise Error.new('invalid-relationships', name) unless root

        Pptx.all(root, 'pkg:Relationship').each_with_object({}) do |entry, result|
          key = entry['Id']
          raise Error.new('invalid-relationships', name) if key.nil? || result.key?(key)

          result[key] = entry
        end
      end

      def related(part, rels, key, kind)
        entry = rels[key]
        if !entry || entry['Type'] != "#{NS['r']}/#{kind}" || ![nil, 'Internal'].include?(entry['TargetMode'])
          raise Error.new('invalid-relationship', "#{part}:#{key}")
        end

        url = URI.parse(entry['Target'])
        path = URI::DEFAULT_PARSER.unescape(url.path.to_s)
        if url.scheme || url.host || url.query || url.fragment || path.empty? || path.match?(/[\\\x00-\x1F]/)
          raise Error.new('invalid-relationship-target', entry['Target'])
        end

        segments = path.start_with?('/') ? [] : part.split('/')[0...-1]
        path.split('/').each do |segment|
          next if segment.empty? || segment == '.'

          if segment == '..'
            raise Error.new('invalid-relationship-target', path) if segments.empty?

            segments.pop
          else
            segments.push(segment)
          end
        end
        target = segments.join('/')
        raise Error.new('missing-part', target) unless @zip.find_entry(target)

        target
      end

      def attached_baseline(part, root, rels)
        baselines = Pptx.all(root, 'p:custDataLst/p:custData').filter_map do |carrier|
          tree = xml(related(part, rels, Pptx.rid(carrier), 'customXml'))
          Pptx.at(tree, '/sc:baseline')
        end
        raise Error, 'multiple-baselines' if baselines.length > 1
        return unless (node = baselines.first)

        if node['version'] != '1' || node['encoding'] != 'base64' || !node.element_children.empty?
          raise Error, 'unsupported-baseline-version'
        end

        begin
          payload = Base64.strict_decode64(node.text)
        rescue ArgumentError => e
          raise Error.new('invalid-baseline', e.message)
        end
        raise Error, 'baseline-digest-mismatch' unless Pptx.digest(payload) == node['sha256']

        Baseline.new(payload)
      end

      def bind_objects(part, root, rels, baseline)
        bindings = {}
        sheets = {}
        Pptx.all(root, 'p:sldIdLst/p:sldId').each do |slide|
          slide_part = related(part, rels, Pptx.rid(slide), 'slide')
          slide_rels = relationships(slide_part)
          Pptx.all(xml(slide_part), '//p:nvPr[p:custDataLst/p:tags]').each do |props|
            tag_ref = Pptx.at(props, 'p:custDataLst/p:tags')
            tags = xml(related(slide_part, slide_rels, Pptx.rid(tag_ref), 'tags'))
            entries = Pptx.all(tags, '/p:tagLst/p:tag')
            all_tags = entries.to_h { |entry| [entry['name'], entry['val']] }
            actual = all_tags.select { |name, _| name&.start_with?('SCJSON_') }
            next if actual.empty?

            key = actual.fetch('SCJSON_OBJECT', '')
            raise Error.new('export-instance-mismatch', key) if actual['SCJSON_INSTANCE'] != baseline.manifest['instance']
            raise Error.new('baseline-digest-mismatch', key) if actual['SCJSON_BASELINE'] != baseline.digest
            raise Error.new('duplicate-object', key) if bindings.key?(key)
            if entries.length != all_tags.length || actual != baseline.tags(key)
              raise Error.new('object-identity-mismatch', key)
            end

            sheet = baseline.manifest['objects'][key].values_at('chart', 'view', 'sheet')
            raise Error.new('split-sheet', sheet.last) if (sheets[sheet] ||= slide_part) != slide_part
            if Pptx.at(props.parent, 'p:cNvPr')&.[]('id').to_s.empty?
              raise Error.new('missing-shape-id', key)
            end

            bindings[key] = Binding.new(slide: slide_part, node: props.parent.parent)
          end
        end
        bindings
      end
    end
  end
end
