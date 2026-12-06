# frozen_string_literal: true

# Part of the scjson project. Licensed under the BSD 1-Clause License.

require 'bigdecimal'
require 'securerandom'
require_relative 'writer'

module Scjson
  module Pptx
    KINDS = %w[state parallel final history].freeze
    AXES = %w[x y].freeze
    DRAWING = 'transition_drawing'
    TABLE = 'pptx_table_layout'
    FRAME = [1168, 606].freeze
    TABLE_WIDTHS = [76, 186, 68, 68, 135, 158, 181].freeze

    def self.decimal(value)
      text = value.to_s.strip
      raise ArgumentError, "Invalid coordinate #{text.inspect}" unless /\A[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?\z/.match?(text)

      number = BigDecimal(text)
      raise ArgumentError, 'Coordinate is outside the editable range' if number.abs >= 10**10

      number
    end

    def self.plain(value)
      decimal(value).to_s('F').sub(/(\.\d*?)0+\z/, '\1').sub(/\.\z/, '')
    end

    def self.point(x, y)
      { 'x' => x, 'y' => y }
    end

    def self.xy(point)
      AXES.map { |axis| decimal(point.fetch(axis)).to_f }
    end

    def self.aliases(axis)
      upper = axis.upcase
      ["position_#{axis}", "POSITION_#{upper}", "position#{upper}", "pos_#{axis}", "pos#{upper}"]
    end

    def self.coordinates(attrs, axis)
      found = aliases(axis).filter_map { |name| [name, attrs[name]] if attrs.key?(name) }
      if attrs.key?('position')
        legacy = attrs['position']
        value = if legacy.is_a?(Hash)
                  legacy.fetch(axis)
                else
                  legacy.to_s.split(',', -1).fetch(AXES.index(axis))
                end
        found << ['position', value]
      end
      values = found.map { |_, value| decimal(value) }.uniq
      raise ArgumentError, "Conflicting state #{axis} position spellings" if values.length > 1

      [values.first, found]
    end

    def self.extension(node, key, fallback)
      attrs = node.fetch('other_attributes', {})
      return [fallback, true] unless attrs.key?(key)

      data = attrs[key]
      [data.is_a?(String) ? json(data) : data, data.is_a?(String)]
    end

    class Render
      def initialize(source, view)
        @source = source
        @chart = Pptx.json(source)
        @views = view == 'both' ? VIEWS : [view.upcase]
        @title = @chart['name'] || 'Statechart'
        @bubbles = []
        @tables = []
        @states = []
        @by_id = {}
        @pairs = {}
        @objects = {}
        @observations = {}
      end

      def export
        index(@chart, [])
        build_bubbles if @views.include?('BUBBLE')
        build_tables if @views.include?('TABULAR')
        sheets = @tables + (@views.include?('BUBBLE') ? @bubbles : [])
        sheets.each do |sheet|
          sheet[:marks].each do |mark|
            next unless (key = mark[:key])

            @objects[key] = { 'chart' => 'root', 'view' => sheet[:view], 'sheet' => sheet[:id],
                              'role' => mark[:role], 'host' => mark[:host] }
            @objects[key]['pair'] = mark[:pair] if mark[:pair]
            @observations[key] = mark[:observation] if mark[:observation]
          end
        end
        manifest = { 'version' => 1, 'scope' => 'complete', 'instance' => SecureRandom.uuid.upcase,
                     'views' => @views, 'roots' => ['root'],
                     'charts' => [{ 'id' => 'root', 'encoding' => 'base64', 'digest' => Pptx.digest(@source),
                                    'scjson' => Base64.strict_encode64(@source) }],
                     'objects' => @objects, 'pairs' => @pairs,
                     'positions' => { 'observations' => @observations } }
        baseline = Baseline.new(JSON.generate(manifest))
        [Writer.new(sheets, baseline).write, baseline.payload]
      end

      private

      def children(node)
        groups = KINDS.to_h { |kind| [kind, Array(node[kind])] }
        order = node['state_order'] || node['region_order']
        return groups.flat_map { |kind, values| values.each_with_index.map { |value, i| [kind, i, value] } } unless order

        offsets = Hash.new(0)
        ordered = order.map do |kind|
          index = offsets[kind]
          offsets[kind] += 1
          [kind, index, groups.fetch(kind).fetch(index)]
        end
        if groups.any? { |kind, values| kind != 'history' && values.length != offsets[kind] }
          raise ArgumentError, 'State order omits a child'
        end
        ordered + groups['history'].each_with_index.drop(offsets['history']).map { |value, i| ['history', i, value] }
      end

      def sheet(list, view, suffix)
        id = "%s-%03d" % [view[0], list.length + 1]
        title = "#{@title} · #{suffix}"
        frame = { key: "FRAME-#{id}", role: 'FRAME', host: { 'sheet' => id }, bounds: [0, 0, *FRAME],
                  observation: { 'kind' => 'frame', 'dimensions' => FRAME } }
        heading = { role: 'TITLE', bounds: [0, -58, 1100, 44], caption: title }
        list.push(id: id, view: view, title: title, marks: [frame, heading], tag_count: Hash.new(0)).last
      end

      def index(node, scope)
        items = children(node)
        return nil if items.empty? && !scope.empty?

        authored = items.any? do |_, _, child|
          child['other_attributes'] || Array(child['transition']).any? { |transition| transition.fetch('other_attributes', {}).key?(DRAWING) }
        end
        page_size = authored ? [items.length, 8].max : 8
        pages = items.each_slice(page_size).map.with_index do |batch, i|
          title = scope.empty? ? 'Overview' : scope.join(' / ')
          title = "#{title} · #{i + 1}" if i.positive?
          page = sheet(@bubbles, 'BUBBLE', title)
          states = batch.map.with_index { |(kind, ordinal, child), j| state(page, scope, kind, ordinal, child, j) }
          [page, states]
        end
        return sheet(@bubbles, 'BUBBLE', 'Overview') if pages.empty?

        pages.each { |_, states| states.each { |entry| entry[:detail] = index(entry[:node], entry[:scope]) } }
        pages.first.first
      end

      def state(page, parent, kind, ordinal, node, index)
        scope = parent + [node['id'] || "@#{kind}:#{ordinal}"]
        default = [258 + index % 3 * 244, 74 + index.div(3) * 160]
        attrs = node.fetch('other_attributes', {})
        coords = AXES.each_with_index.to_h do |axis, i|
          authored, = Pptx.coordinates(attrs, axis)
          [axis, authored ? Pptx.plain(authored) : default.fetch(i).to_s]
        end
        entry = { key: 'S%04d' % (@states.length + 1), scope: scope, kind: kind, node: node,
                  coords: coords, bounds: [*Pptx.xy(coords), 178, 64], bubble: page, sheet_owner: parent.last }
        @states << entry
        (@by_id[node['id']] ||= []) << entry if node['id']
        entry
      end

      def target(id)
        choices = @by_id[id]
        choices.first if choices&.length == 1
      end

      def mark(page, key, role, host, bounds, caption: '', fill: nil, observation: nil, **properties)
        native = { key: key, role: role, host: host, bounds: bounds, caption: caption, fill: fill,
                   observation: observation }.merge(properties)
        if role == 'ROUTE'
          page[:marks].insert(2, native)
        else
          page[:marks] << native
        end
        native
      end

      def observation(kind, bounds, caption, **properties)
        { 'kind' => kind, 'values' => { 'origin' => Pptx.point(*bounds.first(2)),
                                        'size' => bounds.last(2), 'caption' => caption }.merge(properties.transform_keys(&:to_s)) }
      end

      def event(transition)
        transition['event'] || '(automatic)'
      end

      def build_bubbles
        @states.each do |source|
          node = source[:node]
          Array(node['transition']).each_with_index { |transition, ordinal| bubble_transition(source, transition, ordinal) }
          Array(node['invoke']).each_with_index do |invoke, i|
            caption = invoke['src'] || invoke['srcexpr'] || '(inline or host supplied)'
            x, y, _, h = source[:bounds]
            add_label(source[:bubble], "INVOKE-#{source[:key]}-#{i}", { 'state' => source[:scope], 'invoke' => i + 1 },
                      Pptx.point(x, y + h + 22 * (i + 1)), "Invoke · #{caption}")
          end
        end
        @states.each do |entry|
          bounds = entry[:bounds]
          caption = entry[:scope].last
          attrs = entry[:node].fetch('other_attributes', {})
          color = attrs.values_at('color', 'COLOR', 'fill').find { |value| /\A#?[A-Fa-f0-9]{6}\z/.match?(value.to_s) }
          default_fill = { 'final' => 'E1F1E5', 'parallel' => 'EDE7F2', 'history' => 'FFF3CD' }.fetch(entry[:kind], 'DDEBF5')
          mark(entry[:bubble], entry[:key], 'STATE', { 'state' => entry[:scope] }, bounds,
               caption: caption, fill: color ? color.delete_prefix('#').upcase : default_fill,
               observation: observation('state', bounds, caption, axes: AXES),
               destination: entry[:detail]&.fetch(:id))
        end
      end

      def bubble_transition(source, transition, ordinal)
        targets = Array(transition['target'])
        label = event(transition)
        label = "#{label} [#{transition['cond']}]" if transition['cond']
        x, y, w, h = source[:bounds]
        page = source[:bubble]
        prefix = "#{source[:key]}-#{ordinal}"
        if targets.empty?
          add_label(page, "STAY-#{prefix}", { 'state' => source[:scope], 'transition' => ordinal },
                    Pptx.point(x, y + h + ordinal * 20), "#{label} · stays")
          return
        end

        drawing, = Pptx.extension(transition, DRAWING, { 'branches' => [] })
        branches = drawing.fetch('branches').to_h { |branch| [branch.fetch('target'), branch] }
        targets.each_with_index do |id, i|
          destination = target(id)
          host = { 'source' => source[:scope], 'transition' => ordinal, 'target' => i, 'target_id' => id }
          if destination.nil?
            add_label(page, "UNRESOLVED-#{prefix}-#{i}", host, Pptx.point(x, y + h + ordinal * 20), "#{label} → #{id}")
            next
          end
          bubble_branch(source, destination, host, "#{prefix}-#{i}", branches.fetch(id, {}), label, targets.count(id) == 1)
        end
      end

      def bubble_branch(source, destination, host, key, branch, label, editable)
        x, y, w, h = source[:bounds]
        tx, ty, _, th = destination[:bounds]
        target_page = destination[:bubble]
        source_page = source[:bubble]
        if source_page.equal?(target_page)
          defaults = if source.equal?(destination)
                       path(Pptx.point(x + 0.75 * w, y), Pptx.point(x + 0.25 * w, y),
                            [Pptx.point(x + w, y - h), Pptx.point(x, y - h)])
                     else
                       path(Pptx.point(x + w, y + h / 2), Pptx.point(tx, ty + th / 2))
                     end
          sheets = { 'local' => source[:sheet_owner] }
          branch_piece(source_page, host.merge('direction' => 'local'), key, branch['local'], sheets, defaults, label, editable)
          return
        end

        sheets = { 'outgoing' => source[:sheet_owner], 'incoming' => destination[:sheet_owner] }
        out, incoming = pair('B', source_page, target_page, key, host, source, destination,
                             branch: branch, sheets: sheets, editable: editable)
        leaving = path(Pptx.point(x + w, y + h / 2), Pptx.point(out[0], out[1] + out[3] / 2))
        arriving = path(Pptx.point(incoming[0] + incoming[2], incoming[1] + incoming[3] / 2), Pptx.point(tx, ty + th / 2))
        branch_piece(source_page, host.merge('direction' => 'outgoing'), key, branch['outgoing'], sheets, leaving, label, editable)
        branch_piece(target_page, host.merge('direction' => 'incoming'), key, branch['incoming'], sheets, arriving, '', editable)
      end

      def path(start, finish, handles = nil)
        segment = { 'kind' => handles ? 'cubic' : 'line', 'end' => finish }
        segment.merge!('first' => handles[0], 'second' => handles[1]) if handles
        { 'start' => start, 'segments' => [segment], 'from' => 'free', 'to' => 'free' }
      end

      def path_commands(path)
        commands = [['moveTo', { 'start' => path.fetch('start') }]]
        path.fetch('segments').each do |segment|
          case segment.fetch('kind')
          when 'line'
            commands << ['lnTo', { 'end' => segment.fetch('end') }]
          when 'cubic'
            commands << ['cubicBezTo', %w[first second end].to_h { |key| [key, segment.fetch(key)] }]
          else
            raise ArgumentError, 'Unsupported freeform path segment'
          end
        end
        raise ArgumentError, 'A route needs at least one segment' if commands.length < 2

        commands
      end

      def branch_piece(page, host, key, authored, sheets, fallback, label, editable)
        direction = host.fetch('direction')
        if authored && authored['sheet'] != sheets[direction]
          raise ArgumentError, "Authored route #{key} uses another sheet"
        end
        geometry = authored&.fetch('path', fallback) || fallback
        commands = path_commands(geometry)
        native = commands.map { |name, points| [name, points.values.map { |point| Pptx.xy(point) }] }
        xs, ys = native.flat_map(&:last).transpose
        bounds = [xs.min, ys.min, [1, xs.max - xs.min].max, [1, ys.max - ys.min].max]
        points = {}
        commands.each_with_index do |(_, vertices), i|
          vertices.each do |part, point|
            field = i.zero? ? part : "#{i - 1}.#{part}"
            Pptx.xy(point).zip(AXES).each { |number, axis| points["#{field}.#{axis}"] = number }
          end
        end
        suffix = "#{page[:id]}-#{key}-#{direction.upcase}"
        seed = { 'sheets' => sheets, 'geometry' => geometry }
        observed = if editable
                     { 'kind' => 'route', 'values' => { 'commands' => native.map(&:first), 'points' => points },
                       'seed' => seed }
                   end
        mark(page, "ROUTE-#{suffix}", 'ROUTE', host, bounds, path: native, observation: observed)
        return if label.empty?

        origin = authored&.fetch('label', nil) || Pptx.point(bounds[0] + bounds[2] / 2 - 45, bounds[1] - 24)
        label_seed = { 'sheets' => sheets, 'geometry' => origin } if editable && direction == 'outgoing'
        add_label(page, "LABEL-#{suffix}", host, origin, label, seed: label_seed)
      end

      def add_label(page, key, host, origin, caption, seed: nil)
        bounds = [*Pptx.xy(origin), 220, 22]
        observed = observation(seed ? 'label' : 'caption', bounds, caption)
        observed['seed'] = seed if seed
        mark(page, key, 'LABEL', host, bounds, caption: caption, observation: observed)
      end

      def pair(view, leaving, arriving, key, host, source, destination, branch: {}, sheets: {}, editable: false, row: nil)
        id = "PAIR-#{view}-#{key}"
        keys = ["OUT-#{id}", "IN-#{id}"]
        @pairs[id] = keys
        tags = [['outgoing', leaving, arriving, 'OUTPUT', "To #{destination[:scope].last}"],
                ['incoming', arriving, leaving, 'INPUT', "From #{source[:scope].last}"]]
        tags.zip(keys).map do |(direction, page, peer, role, caption), tag_key|
          slot = page[:tag_count][direction]
          page[:tag_count][direction] += 1
          x = view == 'T' ? 900 : (role == 'OUTPUT' ? 990 : 34)
          geometry = { 'origin' => Pptx.point(x, 50 + 41 * slot), 'width' => 122, 'height' => 35, 'rotation' => 0 }
          geometry = branch.fetch(direction, {}).fetch('tag', geometry)
          dims = %w[width height rotation].map { |field| Pptx.decimal(geometry.fetch(field)).to_f }
          width, height, rotation = dims
          raise ArgumentError, 'Invalid tag dimensions or rotation' unless width.positive? && height.positive? && rotation >= 0 && rotation < 360

          bounds = [*Pptx.xy(geometry.fetch('origin')), width, height]
          caption = "#{row} · #{caption}" if row
          observed = observation(editable ? 'tag' : 'caption', bounds, caption, rotation: rotation)
          observed['seed'] = { 'sheets' => sheets, 'geometry' => geometry } if editable
          mark(page, tag_key, role, host.merge('direction' => direction), bounds, caption: caption,
               fill: role == 'OUTPUT' ? 'FFE7BF' : 'CDEEE3', rotation: rotation,
               observation: observed, destination: peer[:id], pair: id)
          bounds
        end
      end

      def table_rows
        @states.flat_map do |entry|
          key = entry[:key]
          caption = entry[:scope].join(' / ')
          state = [[key, caption, *entry[:coords].values_at(*AXES), entry[:kind].capitalize, '', ''], entry, nil]
          transitions = Array(entry[:node]['transition']).map.with_index do |transition, i|
            targets = Array(transition['target'])
            text = [format('T-%s-%03d', key, i + 1), "#{caption} · #{i + 1}", '', '', event(transition),
                    transition.fetch('cond', ''), targets.empty? ? 'Stays in source' : targets.join(', ')]
            [text, nil, [entry, i, targets]]
          end
          invocations = Array(entry[:node]['invoke']).map.with_index do |invoke, i|
            text = [format('I-%s-%03d', key, i + 1), caption, '', '', 'Invoke', '',
                    invoke['src'] || invoke['srcexpr'] || '(inline or host supplied)']
            [text, nil, nil]
          end
          [state, *transitions, *invocations]
        end
      end

      def build_tables
        batches = table_rows.each_slice(12).to_a
        batches = [[]] if batches.empty?
        saved, = Pptx.extension(@chart, TABLE, { 'tables' => {} })
        bridges = []
        batches.each_with_index do |batch, index|
          page = sheet(@tables, 'TABULAR', "Transition table #{index + 1}")
          cells = []
          rows = [['ID', 'State / source', 'X', 'Y', 'Event / kind', 'Guard', 'Target / invoke']]
          batch.each do |text, entry, bridge|
            row = text.first
            rows << text
            bridges << [page, row, bridge] if bridge
            next unless entry

            entry[:table] = page
            AXES.each_with_index do |axis, i|
              cells << { 'row' => row, 'column' => i + 2, 'axis' => axis,
                         'state' => entry[:scope], 'baseline' => text[i + 2] }
            end
          end
          add_table(page, rows, cells, saved.fetch('tables').fetch(page[:id], {}))
        end
        bridges.each do |page, row, (source, ordinal, targets)|
          targets.each_with_index do |id, i|
            destination = target(id)
            next if !destination || destination[:table].equal?(page)

            host = { 'source' => source[:scope], 'transition' => ordinal, 'target' => i, 'target_id' => id }
            pair('T', page, destination[:table], "#{source[:key]}-#{ordinal}-#{i}", host, source, destination, row: row)
          end
        end
      end

      def add_table(page, rows, cells, saved)
        by_id = rows.to_h { |row| [row.first, row] }
        origin = Pptx.xy(saved.fetch('origin', Pptx.point(0, 0)))
        widths = saved.fetch('column_widths', TABLE_WIDTHS).map { |n| Pptx.decimal(n).to_f }
        order = saved.fetch('row_order', by_id.keys)
        heights = saved.fetch('row_heights', by_id.keys.to_h { |key| [key, key == 'ID' ? 34 : 44] })
        heights = heights.transform_values { |n| Pptx.decimal(n).to_f }
        unless widths.length == TABLE_WIDTHS.length && order.sort == by_id.keys.sort &&
               heights.keys.sort == by_id.keys.sort && (widths + heights.values).all?(&:positive?)
          raise ArgumentError, "Saved table layout does not match #{page[:id]}"
        end
        captions = by_id.to_h do |row_id, row|
          edit_columns = cells.filter_map { |cell| cell['column'] if cell['row'] == row_id }
          fields = row.each_index.reject { |i| i.zero? || edit_columns.include?(i) }.to_h { |i| [i.to_s, row[i]] }
          [row_id, fields]
        end
        values = { 'origin' => Pptx.point(*origin), 'column_widths' => widths, 'row_order' => order, 'row_heights' => heights }
        observed = { 'kind' => 'table', 'values' => values, 'coordinate_cells' => cells, 'captions' => captions }
        mark(page, "GRID-#{page[:id]}", 'TABLE', { 'table' => page[:id] },
             [*origin, widths.sum, heights.values.sum], observation: observed,
             table: [widths, order.map { |key| heights.fetch(key) }, order.map { |key| by_id.fetch(key) }])
      end
    end
  end
end
