-- Part of the scjson project. Licensed under the BSD 1-Clause License.

local package = require('pptx.package')
local p, a, null = package.p, package.a, package.null
local child, children, descendants = package.child, package.children, package.descendants
local array, object = package.array, package.object
local fail = package.fail
local layout = {}

local axes = { 'x', 'y' }
local state_kinds = { 'state', 'parallel', 'final', 'history' }
local branch_kinds = { route = true, label = true, tag = true }
local table_key, drawing_key = 'pptx_table_layout', 'transition_drawing'
local tolerance = 0.01 / 0.75
local emu = 9525

local function table_value(value)
    return type(value) == 'table' and value ~= null
end

local function require_value(test, message)
    if not test then error(message, 0) end
end

local function sorted_keys(values)
    local keys = {}
    for key in pairs(values) do keys[#keys + 1] = key end
    table.sort(keys)
    return keys
end

local function copy(value)
    if not table_value(value) then return value end
    local result = setmetatable({}, getmetatable(value))
    for key, item in pairs(value) do result[key] = copy(item) end
    return result
end

local function different(left, right, physical)
    if left == right then return false end
    if physical and type(left) == 'number' and type(right) == 'number' then
        return math.abs(left - right) > tolerance
    end
    if not table_value(left) or not table_value(right) then return true end
    local left_type, right_type = getmetatable(left), getmetatable(right)
    if left_type and right_type and left_type.__jsontype ~= right_type.__jsontype then return true end
    for key, item in pairs(left) do
        if different(item, right[key], physical) then return true end
    end
    for key in pairs(right) do
        if left[key] == nil then return true end
    end
    return false
end

local function plain(value)
    require_value(type(value) == 'number' or type(value) == 'string', 'Invalid decimal coordinate.')
    local text = type(value) == 'number' and tostring(value) or value:match('^%s*(.-)%s*$')
    local mantissa, exponent = text:match('^(.-)[eE]([+-]?%d%d?%d?)$')
    if not mantissa then mantissa, exponent = text, '0' end
    local sign, integer, fraction = mantissa:match('^([+-]?)(%d*)%.?(%d*)$')
    if mantissa:find('.', 1, true) == nil then
        sign, integer = mantissa:match('^([+-]?)(%d+)$')
        fraction = ''
    end
    local numeric = tonumber(text)
    require_value(sign and (#integer + #fraction > 0) and numeric and math.abs(numeric) < 1e10,
        'Invalid decimal coordinate.')
    local digits, scale = integer .. fraction, #fraction - tonumber(exponent)
    if not digits:find('[1-9]') then return '0', 0 end
    if scale > 0 then
        local point = #digits - scale
        if point < 0 then
            digits = '0.' .. string.rep('0', -point) .. digits
        else
            digits = digits:sub(1, point) .. '.' .. digits:sub(point + 1)
        end
        digits = digits:gsub('0+$', ''):gsub('%.$', '')
    elseif scale < 0 then
        digits = digits .. string.rep('0', -scale)
    end
    digits = digits:gsub('^0+', '')
    if digits:sub(1, 1) == '.' then digits = '0' .. digits end
    return (sign == '-' and '-' or '') .. digits, numeric
end

local function aliases(axis)
    local upper = axis:upper()
    return { 'position_' .. axis, 'POSITION_' .. upper, 'position' .. upper, 'pos_' .. axis, 'pos' .. upper }
end

local function coordinates(attributes, axis)
    local found, first = {}, nil
    local function append(key, value)
        local precise = plain(value)
        require_value(not first or first == precise, 'Conflicting state ' .. axis .. ' position spellings.')
        first = precise
        found[#found + 1] = { key = key, value = value }
    end
    attributes = attributes or {}
    for _, key in ipairs(aliases(axis)) do
        if attributes[key] ~= nil then append(key, attributes[key]) end
    end
    local legacy = attributes.position
    if table_value(legacy) then
        append('position', legacy[axis])
    elseif legacy ~= nil then
        require_value(type(legacy) == 'string', 'Invalid legacy state position.')
        local x, y = legacy:match('^([^,]+),([^,]+)$')
        append('position', axis == 'x' and x or y)
    end
    return first, found
end

local function own_attrs(node)
    if not table_value(node.other_attributes) then node.other_attributes = object() end
    return node.other_attributes
end

local function state(root, path)
    require_value(table_value(path) and #path > 0, 'Invalid state locator.')
    for _, key in ipairs(path) do
        require_value(type(key) == 'string', 'Invalid state locator.')
        local matched
        if key:sub(1, 1) == '@' then
            local kind, ordinal = key:match('^@([a-z]+):(%d+)$')
            require_value((kind == 'state' or kind == 'parallel' or kind == 'final' or kind == 'history') and root[kind],
                'Invalid anonymous state locator.')
            matched = root[kind][tonumber(ordinal) + 1]
            require_value(matched and not matched.id, 'Anonymous state identity changed.')
        else
            for _, kind in ipairs(state_kinds) do
                for _, node in ipairs(root[kind] or {}) do
                    if node.id == key then
                        require_value(not matched, 'Ambiguous state identity: ' .. key .. '.')
                        matched = node
                    end
                end
            end
        end
        require_value(matched, 'Missing state identity: ' .. key .. '.')
        root = matched
    end
    return root
end

local function strip_layout(node, kind)
    local attrs = node.other_attributes
    if attrs then
        if kind == 'root' then
            attrs[table_key] = nil
        elseif kind == 'transition' then
            attrs[drawing_key] = nil
        else
            attrs.position = nil
            for _, axis in ipairs(axes) do
                for _, name in ipairs(aliases(axis)) do attrs[name] = nil end
            end
        end
        if not next(attrs) then node.other_attributes = nil end
    end
    for _, label in ipairs({ 'state', 'parallel', 'final', 'history', 'transition' }) do
        for _, member in ipairs(node[label] or {}) do strip_layout(member, label) end
    end
end

local function behavior(doc, kind)
    local values = copy(doc)
    strip_layout(values, kind)
    return values
end

local function transition(doc, owner)
    local ordinal, index = math.tointeger(owner[2]), math.tointeger(owner[3])
    require_value(ordinal and index and ordinal >= 0 and index >= 0 and type(owner[4]) == 'string',
        'Invalid transition locator.')
    local transitions = state(doc, owner[1]).transition or {}
    local target = owner[4]
    local t = transitions[ordinal + 1]
    local targets = t and t.target or {}
    local count = 0
    for _, candidate in ipairs(targets) do
        if candidate == target then count = count + 1 end
    end
    require_value(targets[index + 1] == target and count == 1, 'Ambiguous transition target mapping.')
    return t, transitions, ordinal + 1
end

local function metadata(node, key, default)
    local stored = (node.other_attributes or {})[key]
    if stored == nil then return default, true end
    local from_string = type(stored) == 'string'
    local value = from_string and package.json_object(stored) or stored
    require_value(table_value(value) and value.version == 1, 'Expected version 1 ' .. key .. '.')
    return value, from_string
end

local function set_metadata(node, key, value, lexical)
    own_attrs(node)[key] = lexical and package.encode_json(value) or value
end

local function half(doc, owner, seed)
    local t = transition(doc, owner)
    local value, lexical = metadata(t, drawing_key, object({ version = 1, branches = array() }))
    local target, direction = owner[4], owner[5]
    require_value(direction == 'outgoing' or direction == 'incoming' or direction == 'local',
        'Invalid branch tag direction.')
    local branch
    for _, candidate in ipairs(value.branches) do
        if candidate.target == target then
            require_value(not branch, 'Expected one drawing branch per authored target.')
            branch = candidate
        end
    end
    if not seed then return branch and branch[direction] or {}, t, value, lexical end
    if not branch then
        branch = object({ target = target })
        value.branches[#value.branches + 1] = branch
    end
    local sheets = seed.sheets
    require_value(table_value(sheets) and next(sheets), 'Missing coordinate seed sheets.')
    for key, sheet in pairs(sheets) do
        if not branch[key] then branch[key] = object({ sheet = sheet }) end
        require_value(branch[key].sheet == sheet and not (branch['local'] and sheets.incoming and sheets.outgoing),
            'The authored drawing uses another sheet.')
    end
    require_value(branch[direction], 'Missing branch for the requested sheet.')
    return branch[direction], t, value, lexical
end

local function branch_point(record, field, seed)
    local names = { tag = 'tag', label = 'label', route = 'path' }
    local name = names[field.kind]
    if not record[name] and seed then record[name] = copy(seed.geometry) end
    local geometry = record[name]
    local axis = field.name:match('([xy])$')
    require_value(axis, 'Invalid branch coordinate.')
    if not geometry then return {}, axis end
    if name == 'tag' then return geometry.origin or {}, axis end
    if name == 'label' then return geometry, axis end
    if field.name:match('^start%.[xy]$') then return geometry.start or {}, axis end
    local ordinal, vertex = field.name:match('^(%d+)%.([a-z]+)%.[xy]$')
    local segment = ordinal and geometry.segments[tonumber(ordinal) + 1]
    require_value(segment and segment[vertex], 'Invalid route point identity.')
    return segment[vertex], axis
end

local function read_saved(doc, field)
    if field.kind == 'state' then
        return coordinates(state(doc, field.owner).other_attributes, field.name)
    end
    if branch_kinds[field.kind] then
        local points, axis = branch_point(half(doc, field.owner), field)
        if points[axis] ~= nil then
            local _, number = plain(points[axis])
            return number
        end
        return
    end
    local value = metadata(doc, table_key, object({ version = 1, tables = object() }))
    return (value.tables[field.owner[1]] or {})[field.name]
end

local function write_value(doc, field, value, seed)
    if field.kind == 'state' then
        local attrs = own_attrs(state(doc, field.owner))
        local _, matches = coordinates(attrs, field.name)
        if #matches == 0 then matches[1] = { key = 'position_' .. field.name, value = '' } end
        for _, found in ipairs(matches) do
            local scalar = type(found.value) == 'string' and plain(value) or tonumber(value)
            if found.key ~= 'position' then
                attrs[found.key] = scalar
            elseif table_value(attrs.position) then
                attrs.position[field.name] = scalar
            else
                local x, y = attrs.position:match('^([^,]+),([^,]+)$')
                attrs.position = field.name == 'x' and scalar .. ',' .. y or x .. ',' .. scalar
            end
        end
    elseif branch_kinds[field.kind] then
        local record, t, drawing, lexical = half(doc, field.owner, seed)
        local point, axis = branch_point(record, field, seed)
        point[axis] = tonumber(value)
        set_metadata(t, drawing_key, drawing, lexical)
    else
        local stored, lexical = metadata(doc, table_key, object({ version = 1, tables = object() }))
        local owner = field.owner[1]
        if not stored.tables[owner] then stored.tables[owner] = object() end
        stored.tables[owner][field.name] = copy(value)
        set_metadata(doc, table_key, stored, lexical)
    end
end

local function path_order(doc, owner)
    local path = half(doc, owner).path
    if not path then return null end
    local kinds = array()
    for _, item in ipairs(path.segments) do kinds[#kinds + 1] = item.kind end
    return kinds
end

local function check_order(original, current, field)
    local target, old = transition(original, field.owner)
    local _, new = transition(current, field.owner)
    local identity, siblings, edited = behavior(target, 'transition'), 0, false
    for index, row in ipairs(old) do
        if not different(identity, behavior(row, 'transition'), false) then
            siblings = siblings + 1
            if different(row, new[index], false) then edited = true end
        end
    end
    require_value(siblings <= 1 or not edited, 'Ambiguous transition order for indistinguishable siblings.')
    if field.kind == 'route' then
        require_value(not different(path_order(original, field.owner), path_order(current, field.owner), false),
            'The current chart changes the route\'s segment sequence.')
    end
end

local function compose(l, r)
    local a, b, c, d, x, y = table.unpack(l)
    local e, f, g, h, u, v = table.unpack(r)
    return { a*e + c*f, b*e + d*f, a*g + c*h, b*g + d*h, a*u + c*v + x, b*u + d*v + y }
end

local function inverse(m)
    local a, b, c, d, x, y = table.unpack(m)
    local det = a*d - b*c
    require_value(math.abs(det) >= 1e-12, 'Singular sheet frame.')
    return { d/det, -b/det, -c/det, a/det, (c*y - d*x)/det, (b*x - a*y)/det }
end

local function integer(node, attr)
    local raw = node and node.attrs[attr]
    local value = raw and raw:match('^[+-]?%d+$') and tonumber(raw)
    local n = value and math.tointeger(value)
    require_value(n, 'Invalid native integer: ' .. attr .. '.')
    return n
end

local function pair(node, key, x, y)
    local member = child(node, a, key)
    return integer(member, x)/emu, integer(member, y)/emu
end

local function native_transform(element, group)
    local node = child(element, p, 'xfrm')
        or child(child(element, p, 'spPr'), a, 'xfrm')
        or child(child(element, p, 'grpSpPr'), a, 'xfrm')
    require_value(node, 'Missing native object transform.')
    local x, y = pair(node, 'off', 'x', 'y')
    local w, h = pair(node, 'ext', 'cx', 'cy')
    local angle = math.rad((node.attrs.rot and integer(node, 'rot') or 0)/60000)
    local fx, fy = node.attrs.flipH, node.attrs.flipV
    local sx = (fx == '1' or fx == 'true') and -1 or 1
    local sy = (fy == '1' or fy == 'true') and -1 or 1
    local cos, sin = math.cos(angle), math.sin(angle)
    local a, b, c, d = cos*sx, sin*sx, -sin*sy, cos*sy
    local matrix = { a, b, c, d, x + w/2 - (a*w + c*h)/2, y + h/2 - (b*w + d*h)/2 }
    if group then
        local u, v = pair(node, 'chOff', 'x', 'y')
        local cw, ch = pair(node, 'chExt', 'cx', 'cy')
        require_value(math.min(cw, ch, w, h) > 0, 'Singular enclosing group.')
        matrix = compose(matrix, { w/cw, 0, 0, h/ch, -u*w/cw, -v*h/ch })
    end
    return matrix, w, h
end

local function native_matrix(element)
    local transform, w, h = native_transform(element, false)
    local group = element.link
    while group do
        if group.name == p .. '|grpSp' then transform = compose(native_transform(group, true), transform) end
        group = group.link
    end
    return transform, w, h
end

local function frame_matrix(element, dimensions)
    local native, w, h = native_matrix(element)
    local width, height = table.unpack(dimensions)
    require_value(type(width) == 'number' and type(height) == 'number' and math.min(width, height, w, h) > 0,
        'Singular sheet frame.')
    return inverse(compose(native, { w/width, 0, 0, h/height, 0, 0 }))
end

local function round(value)
    return math.floor(value*1e8 + 0.5)/1e8
end

local function caption(element)
    local words = {}
    for _, text in ipairs(descendants(element, a, 't')) do words[#words + 1] = table.concat(text.text) end
    return table.concat(words)
end

local function add(output, chart, kind, owner, name, value, initial, native)
    output[#output + 1] = {
        field = { chart = chart, kind = kind, owner = owner, name = name },
        value = value, initial = initial, native = native,
    }
end

local function branch_owner(host)
    return array({ host.source, host.transition, host.target, host.target_id, host.direction })
end

local route_points = { moveTo = { 'start' }, lnTo = { 'end' }, cubicBezTo = { 'first', 'second', 'end' } }

local function observe_route(output, descriptor, values, element, matrix, w, h)
    local paths = descendants(element, a, 'path')
    require_value(#paths == 1, 'Expected one editable freeform path.')
    local path = paths[1]
    local pw, ph = integer(path, 'w'), integer(path, 'h')
    require_value(math.min(pw, ph) > 0, 'Invalid freeform coordinate extent.')
    require_value(#values.commands == #path.children, 'The route changes its segment sequence.')
    local a1, b1, c1, d1, x, y = table.unpack(matrix)
    local owner = branch_owner(descriptor.host)
    for index, command in ipairs(path.children) do
        local name = values.commands[index]
        local names, points = route_points[name], children(command, a, 'pt')
        require_value(names and command.name == a .. '|' .. name and #points == #names
            and ((index == 1) == (name == 'moveTo')), 'The route changes its segment sequence.')
        for vertex, point in ipairs(points) do
            local u, v = integer(point, 'x')*w/pw, integer(point, 'y')*h/ph
            local base = index == 1 and names[vertex] or (index - 2) .. '.' .. names[vertex]
            local coordinates = { x = round(a1*u + c1*v + x), y = round(b1*u + d1*v + y) }
            for _, axis in ipairs(axes) do
                local key = base .. '.' .. axis
                require_value(values.points[key] ~= nil, 'The route changes its segment sequence.')
                add(output, descriptor.chart, 'route', owner, key, coordinates[axis], values.points[key], true)
            end
        end
    end
    local count = 0
    for _ in pairs(values.points) do count = count + 1 end
    require_value(#output == count, 'The route changes its segment sequence.')
end

local function observe_table(output, descriptor, observed, element, transform, origin, issues)
    local tables = descendants(element, a, 'tbl')
    require_value(#tables == 1, 'Expected one editable native table.')
    local widths = array()
    for _, col in ipairs(children(child(tables[1], a, 'tblGrid'), a, 'gridCol')) do
        widths[#widths + 1] = round(integer(col, 'w')/emu*transform[1])
    end
    local values = observed.values
    require_value(#widths > 0 and #widths == #values.column_widths, 'The native table no longer covers reviewed columns.')
    local rows, order, heights = {}, array(), object()
    for _, row in ipairs(children(tables[1], a, 'tr')) do
        local cells = children(row, a, 'tc')
        require_value(#cells == #widths, 'Unexpected native table cell count.')
        local id = caption(cells[1]):match('^%s*(.-)%s*$')
        require_value(id ~= '' and not rows[id], 'Missing or duplicate native table row identity.')
        rows[id], order[#order + 1] = cells, id
        heights[id] = round(integer(row, 'h')/emu*transform[4])
    end
    require_value(#order == #values.row_order, 'The native table no longer covers reviewed rows.')
    for _, key in ipairs(values.row_order) do require_value(rows[key], 'The native table no longer covers reviewed rows.') end
    for key, captions in pairs(observed.captions or {}) do
        for index, expected in pairs(captions) do
            local col = tonumber(index)
            require_value(rows[key] and col and rows[key][col + 1], 'Invalid caption cell mapping.')
            if caption(rows[key][col + 1]) ~= expected then
                issues[#issues + 1] = 'Chart-derived table text changed in ' .. key .. '.'
                break
            end
        end
    end
    local owner = array({ descriptor.host.table })
    local geometry = { origin = origin, row_order = order, column_widths = widths, row_heights = heights }
    for _, key in ipairs({ 'origin', 'row_order', 'column_widths', 'row_heights' }) do
        add(output, descriptor.chart, 'table', owner, key, geometry[key], values[key], key ~= 'row_order')
    end
    for _, cell in ipairs(observed.coordinate_cells or {}) do
        local col = math.tointeger(cell.column)
        local axis = cell.axis
        require_value(col and col > 0 and col < #widths and rows[cell.row] and (axis == 'x' or axis == 'y'),
            'Invalid coordinate cell mapping.')
        local valid, actual = pcall(plain, caption(rows[cell.row][col + 1]))
        if valid then
            add(output, descriptor.chart, 'state', cell.state, axis, actual, plain(cell.baseline), false)
        else
            issues[#issues + 1] = 'Invalid ' .. axis .. ' coordinate in row ' .. cell.row .. '.'
        end
    end
end

local function observe(descriptor, observed, element, frame, issues)
    local output, kind, values = {}, observed.kind, observed.values
    if values.caption and caption(element) ~= values.caption then
        issues[#issues + 1] = 'Chart-derived caption changed.'
    end
    if kind == 'caption' then return output end
    local native, w, h = native_matrix(element)
    local transform = compose(frame, native)
    if kind == 'route' then
        observe_route(output, descriptor, values, element, transform, w, h)
        return output
    end

    local a, b, c, d, x, y = table.unpack(transform)
    local sx, sy = math.sqrt(a*a + b*b), math.sqrt(c*c + d*d)
    local angle = math.rad(tonumber(values.rotation or 0))
    local cos, sin = math.cos(angle), math.sin(angle)
    require_value(math.min(sx, sy) > 0 and math.max(math.abs(a/sx - cos), math.abs(b/sx - sin),
        math.abs(c/sy + sin), math.abs(d/sy - cos)) <= 1e-6, 'The object changes orientation relative to its sheet.')
    local origin = { x = round(x + (a*w + c*h - sx*w)/2), y = round(y + (b*w + d*h - sy*h)/2) }
    if values.size then
        require_value(not different({ round(w*sx), round(h*sy) }, values.size, true),
            'The object changes size relative to its sheet.')
    end
    if kind == 'table' then
        observe_table(output, descriptor, observed, element, transform, origin, issues)
    elseif kind == 'state' or kind == 'tag' or kind == 'label' then
        local owner = kind == 'state' and descriptor.host.state or branch_owner(descriptor.host)
        for _, axis in ipairs(values.axes or axes) do
            require_value(axis == 'x' or axis == 'y', 'Invalid coordinate axis.')
            require_value(type(values.origin[axis]) == 'number', 'Invalid baseline coordinate.')
            add(output, descriptor.chart, kind, owner, axis, origin[axis], values.origin[axis], true)
        end
    else
        error('Unsupported editable object kind ' .. kind .. '.', 0)
    end
    return output
end

local function sheet_key(descriptor, slide)
    return table.concat({ descriptor.chart, descriptor.view, descriptor.sheet, slide }, '\0')
end

local function pair_valid(descriptor, objects, pairs)
    local pair = pairs[descriptor.pair]
    if not pair or #pair ~= 2 then return false end
    for _, key in ipairs(pair) do
        local member = objects[key]
        local direction = member.role == 'OUTPUT' and 'outgoing' or 'incoming'
        if member.host.direction ~= direction then return false end
        for _, property in ipairs({ 'source', 'transition', 'target', 'target_id' }) do
            if different(member.host[property], descriptor.host[property], false) then return false end
        end
    end
    return true
end

local function manifest_positions(inspection)
    local manifest = inspection.baseline.manifest
    local descriptors, observations = manifest.objects, manifest.positions.observations or {}
    if not table_value(observations) then fail('invalid-layout-observations') end
    for key, item in pairs(observations) do
        if not descriptors[key] or not table_value(item) or type(item.kind) ~= 'string' then
            fail('invalid-layout-observations', key)
        end
    end
    return descriptors, observations
end

local function numeric_compare(f, first, second, physical)
    if f.kind ~= 'state' or first == nil or second == nil then return different(first, second, physical) end
    if physical then return math.abs(tonumber(first) - tonumber(second)) > tolerance end
    return plain(first) ~= plain(second)
end

local function collect(inspection, chart, diagnostics)
    local descriptors, observations = manifest_positions(inspection)
    local frames, candidates = {}, {}
    local bindings = inspection.bindings
    for _, key in ipairs(sorted_keys(bindings)) do
        local record = observations[key]
        local descriptor, binding = descriptors[key], bindings[key]
        if record and record.kind == 'frame' and descriptor.chart == chart then
            local sheet = sheet_key(descriptor, binding.slide)
            if frames[sheet] == nil then
                local valid, frame = pcall(frame_matrix, binding.node, record.dimensions)
                frames[sheet] = valid and frame or false
                if not valid then diagnostics[#diagnostics + 1] = key .. ': ' .. tostring(frame) end
            else
                frames[sheet] = false
                diagnostics[#diagnostics + 1] = key .. ': duplicate sheet frame.'
            end
        end
    end
    for _, key in ipairs(sorted_keys(bindings)) do
        local record = observations[key]
        local descriptor, binding = descriptors[key], bindings[key]
        if record and record.kind ~= 'frame' and descriptor.chart == chart then
            local frame = frames[sheet_key(descriptor, binding.slide)]
            local issues = {}
            if not frame then
                issues[1] = 'An intact sheet frame is required.'
            elseif record.kind == 'tag' and not pair_valid(descriptor, descriptors, inspection.baseline.manifest.pairs) then
                issues[1] = 'Paired tags do not identify the same authored branch.'
            else
                local ok, observed = pcall(observe, descriptor, record, binding.node, frame, issues)
                if not ok then
                    issues[#issues + 1] = tostring(observed)
                else
                    for _, item in ipairs(observed) do
                        if numeric_compare(item.field, item.value, item.initial, item.native) then
                            local f = item.field
                            local identity = package.encode_json({ f.chart, f.kind, f.owner, f.name })
                            local candidate = candidates[identity] or { field = f, values = {} }
                            if record.seed then candidate.seed = record.seed end
                            candidate.values[#candidate.values + 1] = item
                            candidates[identity] = candidate
                        end
                    end
                end
            end
            for _, message in ipairs(issues) do diagnostics[#diagnostics + 1] = key .. ': ' .. message end
        end
    end
    return candidates
end

local function masked(value)
    if value == nil then return null end
    return value
end

local function add_candidate(result, candidate, original, current)
    local field = candidate.field
    local initial, current_value = read_saved(original, field), read_saved(current, field)
    if branch_kinds[field.kind] then check_order(original, current, field) end
    local selected = candidate.values[1]
    for _, item in ipairs(candidate.values) do
        if not item.native then selected = item; break end
    end
    local value, physical = selected.value, selected.native
    local prefix = field.chart .. ' ' .. field.kind .. ' ' .. field.name .. ': '
    local compared, disagreement = array(), false
    for _, item in ipairs(candidate.values) do
        compared[#compared + 1] = item.value
        if numeric_compare(field, item.value, value, item.native or physical) then disagreement = true end
    end
    if disagreement then
        result.diagnostics[#result.diagnostics + 1] = prefix .. 'conflicting edits between views.'
    elseif current_value ~= nil and not numeric_compare(field, value, current_value, physical) then
        return
    elseif numeric_compare(field, current_value, initial, false) then
        result.diagnostics[#result.diagnostics + 1] = prefix .. 'position changed in both the chart and deck.'
        compared, disagreement = array({ value }), true
    end
    if disagreement then
        result.conflicts[#result.conflicts + 1] = { field = field, chart_value = masked(current_value), deck_values = compared }
        return
    end
    write_value(copy(current), field, value, candidate.seed)
    local id = #result.changes + 1
    result.changes[id] = { id = id, field = field, before = masked(current_value), after = value }
    return id
end

function layout.review(inspection, chart, original, current)
    if not current and not inspection.attached then fail('fragment-current-required') end
    original = original or package.json_object(inspection.baseline.charts[chart])
    current = copy(current or original)
    local result = { views = inspection.baseline.manifest.views, scope = inspection.scope,
        changes = array(), conflicts = array(), diagnostics = array() }
    local seeds = {}
    if different(behavior(original, 'root'), behavior(current, 'root'), false) then
        result.diagnostics[1] = 'Stale chart behavior for ' .. chart .. '.'
    else
        local candidates = collect(inspection, chart, result.diagnostics)
        for _, key in ipairs(sorted_keys(candidates)) do
            local candidate = candidates[key]
            local ok, id = pcall(add_candidate, result, candidate, original, current)
            if ok and id then
                seeds[id] = candidate.seed
            elseif not ok then
                local field = candidate.field
                result.diagnostics[#result.diagnostics + 1] =
                    field.chart .. ' ' .. field.kind .. ' ' .. field.name .. ': ' .. tostring(id)
            end
        end
    end
    local function apply(ids)
        local output, selected = copy(current), {}
        for _, id in ipairs(ids or {}) do
            if not result.changes[id] then fail('unreviewed-layout-field', id) end
            selected[id] = true
        end
        for id, item in ipairs(result.changes) do
            if selected[id] then write_value(output, item.field, item.after, seeds[id]) end
        end
        return output
    end
    return result, apply
end

return layout
