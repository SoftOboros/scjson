# frozen_string_literal: true

# Part of the scjson project. Licensed under the BSD 1-Clause License.

require_relative 'render'

module Scjson
  module Pptx
    class Layout
      TOLERANCE = 0.01 / 0.75
      EMPTY = Object.new.freeze
      BRANCH_FIELDS = %w[route tag label].freeze
      COMMANDS = { 'moveTo' => %w[start], 'lnTo' => %w[end], 'cubicBezTo' => %w[first second end] }.freeze
      IDENTITY = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0].freeze
      Field = Struct.new(:chart, :kind, :owner, :name) do
        def json
          to_h.transform_keys(&:to_s)
        end
      end

      def initialize(report, chart, original, current)
        @report = report
        @chart = chart
        @original = original
        @current = current
        @manifest = report.baseline.manifest
        @objects = @manifest.fetch('objects')
        @descriptions = @manifest.fetch('positions').fetch('observations', {})
        @diagnostics = []
        @changes = []
        @conflicts = []
        @candidates = Hash.new { |hash, field| hash[field] = [] }
        @seeds = {}
      end

      def review
        unless @descriptions.is_a?(Hash) && @descriptions.all? do |key, item|
          @objects.key?(key) && item.is_a?(Hash) && item['kind'].is_a?(String)
        end
          raise Error, 'invalid-layout-observations'
        end

        if behavior(@original) != behavior(@current)
          @diagnostics << "Stale chart behavior for #{@chart}."
        else
          collect_observations
          compare_candidates
        end
        { 'views' => @manifest['views'], 'scope' => @report.scope, 'changes' => @changes,
          'conflicts' => @conflicts, 'diagnostics' => @diagnostics }
      end

      def apply(indices)
        result = copy(@current)
        @changes.each do |change|
          next unless indices.include?(change.fetch('id'))

          field = Field.new(*change.fetch('field').values_at('chart', 'kind', 'owner', 'name'))
          update(result, field, change.fetch('after'), @seeds[field])
        end
        result
      end

      private

      def copy(value)
        Marshal.load(Marshal.dump(value))
      end

      def behavior(chart)
        clean = copy(chart)
        trim_layout(clean, 'root')
        clean
      end

      def trim_layout(node, kind)
        keys = case kind
               when 'root' then [TABLE]
               when 'transition' then [DRAWING]
               else ['position', *AXES.flat_map { |axis| Pptx.aliases(axis) }]
               end
        if node['other_attributes'].is_a?(Hash)
          keys.each { |key| node['other_attributes'].delete(key) }
          node.delete('other_attributes') if node['other_attributes'].empty?
        end
        return if kind == 'transition'

        KINDS.each { |type| Array(node[type]).each { |child| trim_layout(child, type) } }
        Array(node['transition']).each { |child| trim_layout(child, 'transition') }
      end

      def sheet(key, binding)
        [binding.slide, *@objects.fetch(key).values_at('chart', 'view', 'sheet')]
      end

      def collect_observations
        frames = {}
        @report.bindings.each do |key, binding|
          description = @descriptions[key]
          next unless description && description['kind'] == 'frame'

          address = sheet(key, binding)
          if frames.key?(address)
            frames[address] = nil
            @diagnostics << "#{key}: duplicate sheet frame"
            next
          end
          frames[address] = frame_matrix(binding.node, description.fetch('dimensions'))
        rescue ArgumentError, KeyError, TypeError, IndexError => e
          frames[address] = nil
          @diagnostics << "#{key}: #{e.message}"
        end

        @report.bindings.each do |key, binding|
          description = @descriptions[key]
          next unless description && description['kind'] != 'frame'

          frame = frames[sheet(key, binding)]
          raise ArgumentError, 'An intact sheet frame is required' unless frame

          descriptor = @objects.fetch(key)
          if description['kind'] == 'tag' && !descriptor['pair']
            raise ArgumentError, 'Editable tag is missing its pair'
          end
          observations(descriptor, description, binding.node, frame, key).each do |field, value, initial, physical|
            next unless different?(value, initial, physical)

            @candidates[field] << [value, physical]
            @seeds[field] = description['seed']
          end
        rescue ArgumentError, KeyError, TypeError, IndexError => e
          @diagnostics << "#{key}: #{e.message}"
        end
      end

      def observations(descriptor, description, element, frame, key)
        host = descriptor.fetch('host')
        chart = descriptor.fetch('chart')
        values = description.fetch('values')
        kind = description.fetch('kind')
        if values.key?('caption') && caption(element) != values['caption']
          @diagnostics << "#{key}: Chart-derived caption changed."
        end
        return [] if kind == 'caption'

        matrix, w, h = native_matrix(element)
        transform = compose(frame, matrix)
        if kind == 'route'
          return route_points(element, transform, w, h, values).map do |name, point|
            [Field.new(chart, kind, branch_owner(host), name), point, values.fetch('points').fetch(name), true]
          end
        end
        a, b, c, d, x, y = transform
        sx = Math.hypot(a, b)
        sy = Math.hypot(c, d)
        angle = Pptx.decimal(values.fetch('rotation', 0)).to_f * Math::PI / 180
        ca, sa = Math.cos(angle), Math.sin(angle)
        if [sx, sy].min <= 0 || [a / sx - ca, b / sx - sa, c / sy + sa, d / sy - ca].map(&:abs).max > 1e-6
          raise ArgumentError, 'The object changes orientation relative to its sheet'
        end
        origin = Pptx.point((x + (a * w + c * h - sx * w) / 2).round(8), (y + (b * w + d * h - sy * h) / 2).round(8))
        if values['size'] && different?([(w * sx).round(8), (h * sy).round(8)], values['size'], true)
          raise ArgumentError, 'The object changes size relative to its sheet'
        end

        case kind
        when 'table'
          table_observations(chart, host.fetch('table'), element, transform, origin, description, key)
        when 'state', 'label', 'tag'
          owner = kind == 'state' ? host.fetch('state') : branch_owner(host)
          values.fetch('axes', AXES).map do |axis|
            [Field.new(chart, kind, owner, axis), origin.fetch(axis), values.fetch('origin').fetch(axis), true]
          end
        else
          raise ArgumentError, "Unsupported editable object kind #{kind}"
        end
      end

      def caption(node)
        Pptx.all(node, './/a:t').map(&:text).join
      end

      def table_observations(chart, owner, element, transform, origin, observation, key)
        values = observation.fetch('values')
        scale_x, _, _, scale_y = transform
        table = Pptx.at(element, './/a:tbl')
        raise ArgumentError, 'Expected a native table' unless table

        widths = Pptx.all(table, 'a:tblGrid/a:gridCol').map { |col| (pixels(col['w']) * scale_x).round(8) }
        rows = {}
        heights = {}
        Pptx.all(table, 'a:tr').each do |row|
          cells = Pptx.all(row, 'a:tc').to_a
          raise ArgumentError, 'Unexpected native table cell count' if cells.length != widths.length || cells.empty?

          id = caption(cells.first).strip
          raise ArgumentError, 'Missing or duplicate native table row identity' if id.empty? || rows.key?(id)

          rows[id] = cells
          heights[id] = (pixels(row['h']) * scale_y).round(8)
        end
        order = rows.keys
        if order.sort != values.fetch('row_order').sort || widths.length != values.fetch('column_widths').length
          raise ArgumentError, 'The native table no longer covers the reviewed rows and columns'
        end
        observation.fetch('captions', {}).each do |row, captions|
          next if captions.all? { |column, expected| caption(rows.fetch(row).fetch(Integer(column))) == expected }

          @diagnostics << "#{key}: Chart-derived table text changed in #{row}."
        end

        candidates = { 'origin' => origin, 'row_order' => order, 'column_widths' => widths, 'row_heights' => heights }.map do |name, value|
          [Field.new(chart, 'table', [owner], name), value, values.fetch(name), name != 'row_order']
        end
        observation.fetch('coordinate_cells', []).each do |cell|
          row, column, axis = cell.values_at('row', 'column', 'axis')
          unless AXES.include?(axis) && column.is_a?(Integer) && column.positive? && column < widths.length
            raise ArgumentError, 'Invalid coordinate cell mapping'
          end

          begin
            value = Pptx.decimal(caption(rows.fetch(row).fetch(column)))
          rescue ArgumentError
            @diagnostics << "#{key}: Invalid #{axis} coordinate in row #{row}."
            next
          end
          state = Field.new(chart, 'state', cell.fetch('state'), axis)
          candidates << [state, value, Pptx.decimal(cell.fetch('baseline')), false]
        end
        candidates
      end

      def route_points(element, matrix, w, h, values)
        paths = Pptx.all(element, './/a:path')
        raise ArgumentError, 'Expected one editable freeform path' unless paths.length == 1

        path = paths.first
        pw = Integer(path['w'])
        ph = Integer(path['h'])
        raise ArgumentError, 'Invalid freeform coordinate extent' unless pw.positive? && ph.positive?

        points = {}
        commands = path.element_children.map.with_index do |segment, i|
          kind = segment.name
          nodes = Pptx.all(segment, 'a:pt')
          names = COMMANDS[kind]
          unless segment.namespace&.href == NS['a'] && names && nodes.length == names.length && i.zero? == (kind == 'moveTo')
            raise ArgumentError, 'Unsupported freeform segment sequence'
          end
          names.zip(nodes).each do |part, point|
            u = Integer(point['x']) * w / pw
            v = Integer(point['y']) * h / ph
            x, y = transform_point(matrix, u, v)
            prefix = i.zero? ? part : "#{i - 1}.#{part}"
            points["#{prefix}.x"] = x.round(8)
            points["#{prefix}.y"] = y.round(8)
          end
          kind
        end
        if commands != values.fetch('commands') || points.keys.sort != values.fetch('points').keys.sort
          raise ArgumentError, 'The route changes its segment sequence'
        end
        points
      end

      def branch_owner(host)
        host.values_at('source', 'transition', 'target', 'target_id', 'direction')
      end

      def compose(left, right)
        a, b, c, d, x, y = left
        e, f, g, h, u, v = right
        [a * e + c * f, b * e + d * f, a * g + c * h, b * g + d * h, a * u + c * v + x, b * u + d * v + y]
      end

      def transform_point(matrix, x, y)
        a, b, c, d, u, v = matrix
        [a * x + c * y + u, b * x + d * y + v]
      end

      def inverse(matrix)
        a, b, c, d, x, y = matrix
        det = a * d - b * c
        raise ArgumentError, 'Degenerate sheet matrix' if det.abs < 1e-12

        [d / det, -b / det, -c / det, a / det, (c * y - d * x) / det, (b * x - a * y) / det]
      end

      def pixels(value)
        Integer(value).fdiv(Writer::EMU)
      end

      def pair(node, local, keys)
        item = Pptx.at(node, "a:#{local}")
        keys.map { |key| pixels(item&.[](key)) }
      end

      def local_matrix(node, group: false)
        xfrm = Pptx.at(node, 'p:spPr/a:xfrm | p:grpSpPr/a:xfrm | p:xfrm')
        raise ArgumentError, 'Missing native transform' unless xfrm

        x, y = pair(xfrm, 'off', AXES)
        w, h = pair(xfrm, 'ext', %w[cx cy])
        raise ArgumentError, 'Degenerate object extent' unless w.positive? && h.positive?

        theta = Integer(xfrm['rot'] || '0').fdiv(60_000) * Math::PI / 180
        fx = %w[1 true].include?(xfrm['flipH']) ? -1 : 1
        fy = %w[1 true].include?(xfrm['flipV']) ? -1 : 1
        cos = Math.cos(theta)
        sin = Math.sin(theta)
        middle = [cos * fx, sin * fx, -sin * fy, cos * fy, x + w / 2, y + h / 2]
        matrix = compose(middle, [1, 0, 0, 1, -w / 2, -h / 2])
        if group
          left, top = pair(xfrm, 'chOff', AXES)
          cw, ch = pair(xfrm, 'chExt', %w[cx cy])
          raise ArgumentError, 'Degenerate group child extent' unless cw.positive? && ch.positive?

          matrix = compose(matrix, [w / cw, 0, 0, h / ch, -left * w / cw, -top * h / ch])
        end
        [matrix, w, h]
      end

      def native_matrix(node)
        matrix, w, h = local_matrix(node)
        node.ancestors.each do |parent|
          next unless parent.name == 'grpSp' && parent.namespace&.href == NS['p']

          group, = local_matrix(parent, group: true)
          matrix = compose(group, matrix)
        end
        [matrix, w, h]
      end

      def frame_matrix(node, dimensions)
        matrix, w, h = native_matrix(node)
        width, height = dimensions.map { |value| Pptx.decimal(value).to_f }
        raise ArgumentError, 'Degenerate sheet dimensions' unless width.positive? && height.positive?

        compose([width / w, 0, 0, height / h, 0, 0], inverse(matrix))
      end

      def different?(a, b, physical)
        return a != b unless physical
        return a != b if a.equal?(EMPTY) || b.equal?(EMPTY)
        if a.is_a?(Array) && b.is_a?(Array)
          return a.length != b.length || a.zip(b).any? { |left, right| different?(left, right, physical) }
        end
        if a.is_a?(Hash) && b.is_a?(Hash)
          return a.keys.sort != b.keys.sort || a.any? { |name, value| different?(value, b[name], physical) }
        end

        (Pptx.decimal(a) - Pptx.decimal(b)).abs > TOLERANCE
      end

      def locate(doc, path)
        raise ArgumentError, 'Invalid state locator' unless path.is_a?(Array) && !path.empty?

        path.reduce(doc) do |node, key|
          if (anonymous = /\A@(state|parallel|final|history):(\d+)\z/.match(key))
            match = node.fetch(anonymous[1]).fetch(anonymous[2].to_i)
            raise ArgumentError, 'Anonymous state identity changed' if match['id']

            match
          else
            matches = KINDS.flat_map { |kind| Array(node[kind]).select { |child| child['id'] == key } }
            raise ArgumentError, "State identity is missing or ambiguous: #{key}" unless matches.length == 1

            matches.first
          end
        end
      end

      def transition(doc, field)
        source, ordinal, branch, target, = field.owner
        unless [ordinal, branch].all? { |index| index.is_a?(Integer) && index >= 0 }
          raise ArgumentError, 'Invalid transition or branch ordinal'
        end

        owner = locate(doc, source).fetch('transition').fetch(ordinal)
        targets = owner.fetch('target')
        unless targets[branch] == target && targets.count(target) == 1
          raise ArgumentError, 'Ambiguous transition target mapping'
        end

        owner
      end

      def drawing_half(doc, field, seed = nil)
        _, _, _, target, direction = field.owner
        raise ArgumentError, 'Invalid branch direction' unless %w[local outgoing incoming].include?(direction)

        node = transition(doc, field)
        stored, lexical = Pptx.extension(node, DRAWING, { 'version' => 1, 'branches' => [] })
        drawing = copy(stored)
        raise ArgumentError, 'Expected version 1 transition drawing' unless drawing['version'] == 1

        matches = drawing.fetch('branches').select { |branch| branch['target'] == target }
        raise ArgumentError, 'Expected one drawing branch per authored target' if matches.length > 1

        selected = matches.first
        if selected.nil? && seed
          selected = { 'target' => target }
          drawing.fetch('branches') << selected
        end
        if seed
          sheets = seed.fetch('sheets')
          sheets.each do |key, sheet|
            half = selected[key] ||= { 'sheet' => sheet }
            if half['sheet'] != sheet || (selected.key?('local') && sheets.length > 1)
              raise ArgumentError, 'The authored drawing uses another sheet'
            end
          end
        end
        [node, drawing, lexical, selected&.fetch(direction, {}) || {}]
      end

      def branch_point(half, field, seed = nil)
        case field.kind
        when 'tag'
          half['tag'] ||= copy(seed.fetch('geometry')) if seed
          half.fetch('tag', {}).fetch('origin', {})
        when 'label'
          half['label'] ||= copy(seed.fetch('geometry')) if seed
          half.fetch('label', {})
        else
          half['path'] ||= copy(seed.fetch('geometry')) if seed
          return {} unless (path = half['path'])

          parts = field.name.split('.')
          if parts.length == 2
            path.fetch(parts[0])
          else
            path.fetch('segments').fetch(Integer(parts[0])).fetch(parts[1])
          end
        end
      end

      def table_layout(doc)
        data, lexical = Pptx.extension(doc, TABLE, { 'version' => 1, 'tables' => {} })
        raise ArgumentError, 'Expected version 1 table layout' unless data['version'] == 1

        [copy(data), lexical]
      end

      def saved(doc, field)
        case field.kind
        when 'state'
          node = locate(doc, field.owner)
          Pptx.coordinates(node.fetch('other_attributes', {}), field.name).first || EMPTY
        when *BRANCH_FIELDS
          _, _, _, half = drawing_half(doc, field)
          value = branch_point(half, field).fetch(field.name.split('.').last, EMPTY)
          value.equal?(EMPTY) ? EMPTY : Pptx.decimal(value)
        else
          data, = table_layout(doc)
          data.fetch('tables').fetch(field.owner.first, {}).fetch(field.name, EMPTY)
        end
      end

      def check_concurrent_order(field)
        return unless BRANCH_FIELDS.include?(field.kind)

        source, ordinal, = field.owner
        old = Array(locate(@original, source)['transition'])
        new = Array(locate(@current, source)['transition'])
        old_key = behavior_transition(old.fetch(ordinal))
        matches = old.each_index.select { |i| behavior_transition(old[i]) == old_key }
        if matches.length > 1 && matches.map { |i| drawing_attribute(old[i]) } != matches.map { |i| drawing_attribute(new[i]) }
          raise ArgumentError, 'Ambiguous order among indistinguishable transitions'
        end
        return unless field.kind == 'route'

        skeleton = [@original, @current].map do |doc|
          half = drawing_half(doc, field).last
          half['path']&.fetch('segments')&.map { |segment| segment.fetch('kind') }
        end
        raise ArgumentError, 'The current chart changes the route segment sequence' if skeleton[0] != skeleton[1]
      end

      def behavior_transition(transition)
        copy(transition).tap { |node| trim_layout(node, 'transition') }
      end

      def drawing_attribute(node)
        node.fetch('other_attributes', {})[DRAWING]
      end

      def review_value(value)
        return nil if value.equal?(EMPTY)

        value.is_a?(BigDecimal) ? Pptx.plain(value) : value
      end

      def compare_candidates
        @candidates.each do |field, candidates|
          before = saved(@original, field)
          current = saved(@current, field)
          check_concurrent_order(field)
          value, physical = candidates.find { |_, native| !native } || candidates.first
          if candidates.any? { |candidate, native| different?(candidate, value, native || physical) }
            conflict(field, current, candidates.map(&:first), 'conflicting edits between views')
          elsif !current.equal?(EMPTY) && !different?(value, current, physical)
            next
          elsif different?(current, before, false)
            conflict(field, current, [value], 'position changed in both the chart and deck')
          else
            seed = @seeds[field]
            update(copy(@current), field, value, seed)
            @changes << { 'id' => @changes.length + 1, 'field' => field.json,
                          'before' => review_value(current), 'after' => review_value(value) }
          end
        rescue ArgumentError, KeyError, TypeError, IndexError => e
          @diagnostics << "#{field.kind} #{field.owner}: #{e.message}"
        end
      end

      def conflict(field, current, values, detail)
        @conflicts << { 'field' => field.json, 'chart_value' => review_value(current),
                        'deck_values' => values.map { |value| review_value(value) } }
        @diagnostics << "#{field.kind} #{field.owner}: #{detail}."
      end

      def update(doc, field, value, seed)
        case field.kind
        when 'state'
          attrs = locate(doc, field.owner)['other_attributes'] ||= {}
          _, found = Pptx.coordinates(attrs, field.name)
          found = [["position_#{field.name}", '']] if found.empty?
          found.each do |key, old|
            changed = old.is_a?(String) ? Pptx.plain(value) : Pptx.decimal(value).to_f
            if key != 'position'
              attrs[key] = changed
            elsif attrs[key].is_a?(Hash)
              attrs[key][field.name] = changed
            else
              fields = attrs[key].split(',')
              fields[AXES.index(field.name)] = changed
              attrs[key] = fields.join(',')
            end
          end
        when *BRANCH_FIELDS
          node, drawing, lexical, half = drawing_half(doc, field, seed)
          point = branch_point(half, field, seed)
          point[field.name.split('.').last] = Pptx.decimal(value).to_f
          attrs = node['other_attributes'] ||= {}
          attrs[DRAWING] = lexical ? JSON.generate(drawing) : drawing
        else
          data, lexical = table_layout(doc)
          row = data.fetch('tables')[field.owner.first] ||= {}
          row[field.name] = value
          attrs = doc['other_attributes'] ||= {}
          attrs[TABLE] = lexical ? JSON.generate(data) : data
        end
      end
    end
  end
end
