-- Part of the scjson project. Licensed under the BSD 1-Clause License.

local package = require('pptx.package')
local writer = require('pptx.writer')
local render = {}
local AXES = { 'x', 'y' }
local KINDS = { 'state', 'parallel', 'final', 'history' }
local FRAME = { 1168, 606 }
local WIDTHS = { 76, 186, 68, 68, 135, 158, 181 }

local function optional(value)
    if value ~= package.null then return value end
end

local function number(value)
    local n = tonumber(value)
    if not n or n ~= n or math.abs(n) >= 1e10 then
        package.fail('invalid-layout', 'Coordinate is outside the editable range')
    end
    return n
end

local function point(x, y)
    return { x = x, y = y }
end

local function xy(value)
    return number(value.x), number(value.y)
end

local function append(list, value)
    list[#list + 1] = value
    return value
end

local function clone(source, addition)
    local result = {}
    for k, v in pairs(source) do result[k] = v end
    for k, v in pairs(addition or {}) do result[k] = v end
    return result
end

local function extension(node, name, default)
    local attrs = optional(node.other_attributes) or {}
    local stored = optional(attrs[name])
    if not stored then return default end
    if type(stored) == 'string' then stored = package.json_object(stored) end
    if type(stored) ~= 'table' or stored.version ~= 1 then package.fail('invalid-layout', name) end
    return stored
end

local function coordinate(attrs, axis)
    local upper, observed = axis:upper(), nil
    local function check(value)
        if value == nil then return end
        local n = number(value)
        if observed and observed ~= n then package.fail('invalid-layout', 'Conflicting state ' .. axis .. ' position spellings') end
        observed = n
    end
    for _, key in ipairs({ 'position_' .. axis, 'POSITION_' .. upper, 'position' .. upper, 'pos_' .. axis, 'pos' .. upper }) do
        check(attrs[key])
    end
    if type(attrs.position) == 'table' then
        check(attrs.position[axis])
    elseif attrs.position then
        local x, y = tostring(attrs.position):match('^([^,]+),([^,]+)$')
        if not x then package.fail('invalid-layout', 'Malformed legacy position') end
        check(axis == 'x' and x or y)
    end
    return observed
end

local function children(node)
    local entries, offsets = {}, {}
    local order = optional(node.state_order) or optional(node.region_order)
    for _, kind in ipairs(KINDS) do offsets[kind] = 0 end
    if order then
        for _, kind in ipairs(order) do
            if not offsets[kind] then package.fail('invalid-layout', 'Unknown child kind') end
            local child = (node[kind] or {})[offsets[kind] + 1]
            if not child then package.fail('invalid-layout', 'State order references an absent child') end
            append(entries, { kind, offsets[kind], child })
            offsets[kind] = offsets[kind] + 1
        end
    end
    for _, kind in ipairs(KINDS) do
        local group = optional(node[kind]) or {}
        if order and kind ~= 'history' and #group ~= offsets[kind] then package.fail('invalid-layout', 'State order omits a child') end
        for i = offsets[kind] + 1, #group do append(entries, { kind, i - 1, group[i] }) end
    end
    return entries
end

local Plan = {}
Plan.__index = Plan

function Plan.new(chart)
    return setmetatable({ chart = chart, title = optional(chart.name) or 'Statechart', states = {}, bubbles = {},
                          tables = {}, by_id = {}, pairs = package.object() }, Plan)
end

function Plan:sheet(list, kind, suffix)
    local id = ('%s-%03d'):format(kind:sub(1, 1), #list + 1)
    local name = self.title .. ' · ' .. suffix
    local marks = {
        { key = 'FRAME-' .. id, role = 'FRAME', host = { sheet = id }, bounds = { 0, 0, FRAME[1], FRAME[2] },
          observation = { kind = 'frame', dimensions = FRAME } },
        { role = 'TITLE', bounds = { 0, -58, 1100, 44 }, caption = name },
    }
    return append(list, { id = id, view = kind, title = name, marks = marks, tags = { outgoing = 0, incoming = 0 } })
end

function Plan:index(node, scope)
    local items = children(node)
    if #items == 0 then
        if #scope == 0 then return self:sheet(self.bubbles, 'BUBBLE', 'Overview') end
        return nil
    end
    local page_size, page, first = 8
    for _, item in ipairs(items) do
        local child = item[3]
        if optional(child.other_attributes) then page_size = #items break end
        for _, transition in ipairs(optional(child.transition) or {}) do
            if (optional(transition.other_attributes) or {}).transition_drawing then page_size = #items break end
        end
    end
    local new_states = {}
    local name = #scope == 0 and 'Overview' or table.concat(scope, ' / ')
    for i, item in ipairs(items) do
        local slot = (i - 1) % page_size
        if slot == 0 then
            local title = i == 1 and name or (name .. ' · ' .. ((i - 1) // page_size + 1))
            page = self:sheet(self.bubbles, 'BUBBLE', title)
            first = first or page
        end
        local kind, ordinal, entry = table.unpack(item)
        local id = optional(entry.id)
        local path = { table.unpack(scope) }
        path[#path + 1] = id or ('@%s:%d'):format(kind, ordinal)
        local attrs = optional(entry.other_attributes) or {}
        local x = coordinate(attrs, 'x') or (258 + slot % 3 * 244)
        local y = coordinate(attrs, 'y') or (74 + slot // 3 * 160)
        local state = { key = ('S%04d'):format(#self.states + 1), scope = path, kind = kind, node = entry,
                        bounds = { x, y, 178, 64 }, bubble = page, sheet_owner = scope[#scope] or package.null }
        append(self.states, state)
        append(new_states, state)
        if id then
            self.by_id[id] = self.by_id[id] or {}
            append(self.by_id[id], state)
        end
    end
    for _, state in ipairs(new_states) do state.detail = self:index(state.node, state.scope) end
    return first
end

function Plan:target(id)
    local states = self.by_id[id]
    if states and #states == 1 then return states[1] end
end

local function mark(sheet, key, role, host, bounds, extra)
    local item = clone({ key = key, role = role, host = host, bounds = bounds }, extra)
    if role == 'ROUTE' then table.insert(sheet.marks, 3, item) else append(sheet.marks, item) end
end

local function observed(kind, bounds, text, extra)
    return { kind = kind, values = clone({ origin = point(bounds[1], bounds[2]), size = { bounds[3], bounds[4] },
                                           caption = text }, extra) }
end

local function label(sheet, key, host, origin, caption, seed)
    local x, y = xy(origin)
    local bounds = { x, y, 220, 22 }
    local observation = observed(seed and 'label' or 'caption', bounds, caption)
    observation.seed = seed
    mark(sheet, key, 'LABEL', host, bounds, { caption = caption, observation = observation })
end

local function event(transition)
    local value = optional(transition.event)
    return value and value ~= '' and value or '(automatic)'
end

local function branch_host(state, ordinal, target, id)
    return { source = state.scope, transition = ordinal, target = target, target_id = id }
end

local function path(start, finish, handles)
    local segment = { kind = handles and 'cubic' or 'line', ['end'] = finish }
    if handles then segment.first, segment.second = handles[1], handles[2] end
    return { start = start, segments = { segment }, from = 'free', to = 'free' }
end

local function commands(path_geometry)
    local items = { { kind = 'moveTo', names = { 'start' }, vertices = { path_geometry.start } } }
    for _, segment in ipairs(path_geometry.segments) do
        if segment.kind == 'line' then
            append(items, { kind = 'lnTo', names = { 'end' }, vertices = { segment['end'] } })
        elseif segment.kind == 'cubic' then
            append(items, { kind = 'cubicBezTo', names = { 'first', 'second', 'end' },
                            vertices = { segment.first, segment.second, segment['end'] } })
        else
            package.fail('invalid-layout', 'Unsupported freeform segment')
        end
    end
    if #items < 2 then package.fail('invalid-layout', 'Expected at least one route segment') end
    return items
end

local function route_piece(sheet, host, key, authored, sheets, defaults, caption, editable)
    local direction = host.direction
    if authored and authored.sheet ~= sheets[direction] then package.fail('invalid-layout', 'Authored route uses another sheet') end
    local geometry = (authored and authored.path) or defaults
    local native, keys, values = {}, {}, package.object()
    local lx, ly, ux, uy = math.huge, math.huge, -math.huge, -math.huge
    for i, instruction in ipairs(commands(geometry)) do
        local points = {}
        for j, name in ipairs(instruction.names) do
            local x, y = xy(instruction.vertices[j])
            points[j] = { x, y }
            lx, ly, ux, uy = math.min(lx, x), math.min(ly, y), math.max(ux, x), math.max(uy, y)
            local field = i == 1 and name or ('%d.%s'):format(i - 2, name)
            values[field .. '.x'], values[field .. '.y'] = x, y
        end
        append(keys, instruction.kind)
        append(native, { kind = instruction.kind, points = points })
    end
    local bounds = { lx, ly, math.max(1, ux - lx), math.max(1, uy - ly) }
    local suffix = ('%s-%s-%s'):format(sheet.id, key, direction:upper())
    local observation
    if editable then
        observation = { kind = 'route', values = { commands = keys, points = values },
                        seed = { sheets = sheets, geometry = geometry } }
    end
    mark(sheet, 'ROUTE-' .. suffix, 'ROUTE', host, bounds, { path = native, observation = observation })
    if caption ~= '' then
        local origin = (authored and authored.label) or point((lx + ux) / 2 - 45, ly - 24)
        local seed = editable and direction == 'outgoing' and { sheets = sheets, geometry = origin } or nil
        label(sheet, 'LABEL-' .. suffix, host, origin, caption, seed)
    end
end

function Plan:pair(view, leaving, arriving, key, host, source, target, options)
    local id = ('PAIR-%s-%s'):format(view, key)
    local names = { 'OUT-' .. id, 'IN-' .. id }
    self.pairs[id] = names
    local tags = {
        { 'outgoing', leaving, arriving, 'OUTPUT', 'To ' .. target.scope[#target.scope] },
        { 'incoming', arriving, leaving, 'INPUT', 'From ' .. source.scope[#source.scope] },
    }
    local results = {}
    for i, info in ipairs(tags) do
        local direction, sheet, peer, role, caption = table.unpack(info)
        local slot = sheet.tags[direction]
        sheet.tags[direction] = slot + 1
        local x = view == 'T' and 900 or (role == 'OUTPUT' and 990 or 34)
        local default = { origin = point(x, 50 + 41 * slot), width = 122, height = 35, rotation = 0 }
        local authored = (options.branch or {})[direction] or {}
        local geometry = authored.tag or default
        local px, py = xy(geometry.origin)
        local w, h, rotation = number(geometry.width), number(geometry.height), number(geometry.rotation)
        if w <= 0 or h <= 0 or rotation < 0 or rotation >= 360 then package.fail('invalid-layout', 'Invalid tag geometry') end
        local bounds = { px, py, w, h }
        local text = options.row and (options.row .. ' · ' .. caption) or caption
        local observation = observed(options.editable and 'tag' or 'caption', bounds, text, { rotation = rotation })
        if options.editable then observation.seed = { sheets = options.sheets, geometry = geometry } end
        mark(sheet, names[i], role, clone(host, { direction = direction }), bounds,
             { caption = text, fill = role == 'OUTPUT' and 'FFE7BF' or 'CDEEE3', rotation = rotation,
               destination = peer.id, pair = id, observation = observation })
        results[i] = bounds
    end
    return table.unpack(results)
end

function Plan:branch(source, target, host, key, branch, caption, editable)
    local x, y, w, h = table.unpack(source.bounds)
    local tx, ty, _, th = table.unpack(target.bounds)
    if source.bubble == target.bubble then
        local defaults
        if source == target then
            defaults = path(point(x + 0.75 * w, y), point(x + 0.25 * w, y), { point(x + w, y - h), point(x, y - h) })
        else
            defaults = path(point(x + w, y + h / 2), point(tx, ty + th / 2))
        end
        route_piece(source.bubble, clone(host, { direction = 'local' }), key, branch['local'],
                    { ['local'] = source.sheet_owner }, defaults, caption, editable)
        return
    end

    local sheets = { outgoing = source.sheet_owner, incoming = target.sheet_owner }
    local out, incoming = self:pair('B', source.bubble, target.bubble, key, host, source, target,
                                    { branch = branch, sheets = sheets, editable = editable })
    local leaving = path(point(x + w, y + h / 2), point(out[1], out[2] + out[4] / 2))
    local arriving = path(point(incoming[1] + incoming[3], incoming[2] + incoming[4] / 2), point(tx, ty + th / 2))
    route_piece(source.bubble, clone(host, { direction = 'outgoing' }), key, branch.outgoing, sheets, leaving, caption, editable)
    route_piece(target.bubble, clone(host, { direction = 'incoming' }), key, branch.incoming, sheets, arriving, '', editable)
end

function Plan:transition(state, transition, ordinal)
    local targets = optional(transition.target) or {}
    local caption = event(transition)
    if optional(transition.cond) then caption = caption .. ' [' .. transition.cond .. ']' end
    local x, y, _, h = table.unpack(state.bounds)
    local fallback = point(x, y + h + ordinal * 20)
    local key = ('%s-%d'):format(state.key, ordinal)
    if #targets == 0 then
        label(state.bubble, 'STAY-' .. key, { state = state.scope, transition = ordinal }, fallback, caption .. ' · stays')
        return
    end
    local drawing = extension(transition, 'transition_drawing', { branches = {} })
    local branches, counts = {}, {}
    for _, branch in ipairs(drawing.branches) do
        if branches[branch.target] then package.fail('invalid-layout', 'Repeated authored drawing branch') end
        branches[branch.target] = branch
    end
    for _, id in ipairs(targets) do counts[id] = (counts[id] or 0) + 1 end
    for i, id in ipairs(targets) do
        local host = branch_host(state, ordinal, i - 1, id)
        local target = self:target(id)
        local branch_key = ('%s-%d'):format(key, i - 1)
        if target then
            self:branch(state, target, host, branch_key, branches[id] or {}, caption, counts[id] == 1)
        else
            label(state.bubble, 'UNRESOLVED-' .. branch_key, host, fallback, caption .. ' → ' .. id)
        end
    end
end

function Plan:build_bubbles()
    for _, state in ipairs(self.states) do
        for i, transition in ipairs(optional(state.node.transition) or {}) do self:transition(state, transition, i - 1) end
        for i, invocation in ipairs(optional(state.node.invoke) or {}) do
            local caption = optional(invocation.src) or optional(invocation.srcexpr) or '(inline or host supplied)'
            local x, y, _, h = table.unpack(state.bounds)
            label(state.bubble, ('INVOKE-%s-%d'):format(state.key, i), { state = state.scope, invoke = i },
                  point(x, y + h + 22 * i), 'Invoke · ' .. caption)
        end
    end
    for _, state in ipairs(self.states) do
        local caption = state.scope[#state.scope]
        local attrs = optional(state.node.other_attributes) or {}
        local color = tostring(optional(attrs.color) or optional(attrs.COLOR) or optional(attrs.fill) or ''):gsub('^#', '')
        local fallback = ({ final = 'E1F1E5', parallel = 'EDE7F2', history = 'FFF3CD' })[state.kind] or 'DDEBF5'
        local fill = #color == 6 and color:match('^%x+$') and color:upper() or fallback
        mark(state.bubble, state.key, 'STATE', { state = state.scope }, state.bounds, {
            caption = caption, fill = fill, destination = state.detail and state.detail.id or nil,
            observation = observed('state', state.bounds, caption, { axes = AXES }),
        })
    end
end

local function invocation_target(item)
    return optional(item.src) or optional(item.srcexpr) or '(inline or host supplied)'
end

function Plan:table_rows()
    local rows = {}
    for _, state in ipairs(self.states) do
        local title = table.concat(state.scope, ' / ')
        local x, y = state.bounds[1], state.bounds[2]
        local kind = state.kind:sub(1, 1):upper() .. state.kind:sub(2)
        append(rows, { row = { state.key, title, ('%.15g'):format(x), ('%.15g'):format(y), kind, '', '' }, state = state })
        for i, transition in ipairs(optional(state.node.transition) or {}) do
            local id = ('T-%s-%03d'):format(state.key, i)
            local targets = optional(transition.target) or {}
            local label = #targets == 0 and 'Stays in source' or table.concat(targets, ', ')
            local row = { id, title .. ' · ' .. i, '', '', event(transition), optional(transition.cond) or '', label }
            append(rows, { row = row, bridge = { state = state, ordinal = i - 1, targets = targets } })
        end
        for i, invocation in ipairs(optional(state.node.invoke) or {}) do
            append(rows, { row = { ('I-%s-%03d'):format(state.key, i), title, '', '', 'Invoke', '', invocation_target(invocation) } })
        end
    end
    return rows
end

local function table_grid(page, rows, coordinates, saved)
    local captions, known, heights, order, row_by_id = {}, {}, {}, {}, {}
    for i, row in ipairs(rows) do
        local id = row[1]
        order[i], heights[id], known[id], row_by_id[id] = id, i == 1 and 34 or 44, true, row
        local values = {}
        for j = 2, #row do values[tostring(j - 1)] = row[j] end
        captions[id] = values
    end
    for _, cell in ipairs(coordinates) do captions[cell.row][tostring(cell.column)] = nil end
    local x, y = xy(saved.origin or point(0, 0))
    local stored_widths = saved.column_widths or WIDTHS
    order = saved.row_order or order
    heights = saved.row_heights or heights
    if #stored_widths ~= #WIDTHS or #order ~= #rows then package.fail('invalid-layout', 'Wrong saved column or row count') end

    local widths, row_heights, ordered, tw, th = {}, {}, {}, 0, 0
    for i, value in ipairs(stored_widths) do
        local width = number(value)
        if width <= 0 then package.fail('invalid-layout', 'Invalid table column extent') end
        widths[i], tw = width, tw + width
    end
    local normalized = {}
    for i, id in ipairs(order) do
        if not known[id] then package.fail('invalid-layout', 'Unknown or duplicate table row ' .. id) end
        known[id] = nil
        local height = number(heights[id])
        if height <= 0 then package.fail('invalid-layout', 'Invalid table row extent') end
        ordered[i], row_heights[i], normalized[id], th = row_by_id[id], height, height, th + height
    end
    local observation = { kind = 'table', coordinate_cells = coordinates, captions = captions,
                          values = { origin = point(x, y), column_widths = widths, row_order = order, row_heights = normalized } }
    mark(page, 'GRID-' .. page.id, 'TABLE', { ['table'] = page.id }, { x, y, tw, th },
         { grid = { widths = widths, heights = row_heights, rows = ordered }, observation = observation })
end

function Plan:build_tables()
    local entries = self:table_rows()
    local layout = extension(self.chart, 'pptx_table_layout', { tables = {} })
    local bridges = {}
    for offset = 1, math.max(1, #entries), 12 do
        local page = self:sheet(self.tables, 'TABULAR', 'Transition table ' .. (#self.tables + 1))
        local rows = { { 'ID', 'State / source', 'X', 'Y', 'Event / kind', 'Guard', 'Target / invoke' } }
        local cells = package.array()
        for index = offset, math.min(offset + 11, #entries) do
            local entry = entries[index]
            local row = append(rows, entry.row)
            if entry.bridge then append(bridges, { page, row[1], entry.bridge }) end
            if entry.state then
                entry.state.table = page
                for i, axis in ipairs(AXES) do
                    append(cells, { row = row[1], column = i + 1, axis = axis, state = entry.state.scope, baseline = row[i + 2] })
                end
            end
        end
        table_grid(page, rows, cells, layout.tables[page.id] or {})
    end
    for _, link in ipairs(bridges) do
        local page, row, branch = table.unpack(link)
        for i, id in ipairs(branch.targets) do
            local target = self:target(id)
            if target and target.table ~= page then
                local key = ('%s-%d-%d'):format(branch.state.key, branch.ordinal, i - 1)
                local host = branch_host(branch.state, branch.ordinal, i - 1, id)
                self:pair('T', page, target.table, key, host, branch.state, target, { row = row })
            end
        end
    end
end

function render.export(source, view)
    local plan = Plan.new(package.json_object(source))
    plan:index(plan.chart, {})
    local views = {}
    if view ~= 'bubble' then
        append(views, 'TABULAR')
        plan:build_tables()
    end
    if view ~= 'tabular' then
        append(views, 'BUBBLE')
        plan:build_bubbles()
    end
    local sheets = { table.unpack(plan.tables) }
    if view ~= 'tabular' then for _, sheet in ipairs(plan.bubbles) do append(sheets, sheet) end end
    local objects, observations = package.object(), package.object()
    for _, sheet in ipairs(sheets) do
        for _, item in ipairs(sheet.marks) do
            if item.key then
                objects[item.key] = { chart = 'root', view = sheet.view, sheet = sheet.id,
                                      role = item.role, host = item.host, pair = item.pair }
                if item.observation then observations[item.key] = item.observation end
            end
        end
    end
    local manifest = { version = 1, scope = 'complete', instance = package.uuid(), views = views, roots = { 'root' },
                       charts = { { id = 'root', encoding = 'base64', digest = package.digest(source),
                                    scjson = package.base64(source) } },
                       objects = objects, pairs = plan.pairs, positions = { observations = observations } }
    local baseline = package.baseline(package.encode_json(manifest))
    return writer.write(sheets, baseline), baseline.payload
end

return render
