-- Part of the scjson project. Licensed under the BSD 1-Clause License.

local json = require('dkjson')
local expat = require('lxp')
local zlib = require('zlib')
local openssl = require('openssl.digest')
local random = require('openssl.rand')
local package = {}

package.p = 'http://schemas.openxmlformats.org/presentationml/2006/main'
package.a = 'http://schemas.openxmlformats.org/drawingml/2006/main'
package.r = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
package.rel = 'http://schemas.openxmlformats.org/package/2006/relationships'
package.baseline_ns = 'urn:scjson:pptx:baseline:1'
package.limit = 32 * 1024 ^ 2
package.expanded_limit = package.limit * 4
package.entry_limit = 4096
package.null = json.null

local function fail(code, detail)
    error(code .. (detail and ': ' .. tostring(detail) or ''), 0)
end
package.fail = fail

function package.array(items)
    return setmetatable(items or {}, { __jsontype = 'array' })
end

function package.object(items)
    return setmetatable(items or {}, { __jsontype = 'object' })
end

function package.encode_json(value)
    return json.encode(value)
end

local function skip_space(input, pos)
    local _, last = input:find('^[ \r\t\n]*', pos)
    return last + 1
end

-- Keep the first registered spelling and reject repeated exact keys, independent
-- of dkjson's last-value behavior for general JSON callers.
local function check_json(input, offset, depth)
    if depth > 100 then fail('invalid-json', 'Nesting exceeds 100 levels') end
    local pos = skip_space(input, offset)
    local first = input:sub(pos, pos)
    if first ~= '{' and first ~= '[' then
        local value, next_pos, reason = json.decode(input, pos, json.null)
        if reason or value == nil then fail('invalid-json', reason) end
        return next_pos
    end

    local object = first == '{'
    local finish = object and '}' or ']'
    local seen = {}
    pos = skip_space(input, pos + 1)
    if input:sub(pos, pos) == finish then return pos + 1 end
    while true do
        if object then
            if input:sub(pos, pos) ~= '"' then fail('invalid-json', 'Expected a property name') end
            local key, next_pos, reason = json.decode(input, pos)
            if reason or seen[key] then fail('invalid-json', reason or ('Duplicate key ' .. key)) end
            seen[key] = true
            pos = skip_space(input, next_pos)
            if input:sub(pos, pos) ~= ':' then fail('invalid-json', 'Expected a property value') end
            pos = pos + 1
        end
        pos = skip_space(input, check_json(input, pos, depth + 1))
        local mark = input:sub(pos, pos)
        if mark == finish then return pos + 1 end
        if mark ~= ',' then fail('invalid-json', 'Expected a separator') end
        pos = skip_space(input, pos + 1)
    end
end

function package.json_object(input)
    if type(input) ~= 'string' or not utf8.len(input) or input:sub(skip_space(input, 1), skip_space(input, 1)) ~= '{' then
        fail('invalid-json', 'Expected a UTF-8 JSON object')
    end
    if skip_space(input, check_json(input, 1, 0)) <= #input then fail('invalid-json', 'Unexpected trailing data') end
    local value, _, reason = json.decode(input, 1, json.null)
    if reason then fail('invalid-json', reason) end
    return value
end

local function hex(bytes)
    return (bytes:gsub('.', function(char) return string.format('%02X', char:byte()) end))
end

function package.digest(bytes)
    return hex(openssl.new('sha256'):final(bytes))
end

function package.uuid()
    local bytes = { random.bytes(16):byte(1, 16) }
    bytes[7] = bytes[7] & 0x0F | 0x40
    bytes[9] = bytes[9] & 0x3F | 0x80
    local value = hex(string.char(table.unpack(bytes)))
    return table.concat({ value:sub(1, 8), value:sub(9, 12), value:sub(13, 16),
                          value:sub(17, 20), value:sub(21) }, '-')
end

local alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
local lookup = {}
for i = 1, #alphabet do lookup[alphabet:sub(i, i)] = i - 1 end
local function letter(number)
    return alphabet:sub(number + 1, number + 1)
end

local function encode_group(group)
    local a, b, c = group:byte(1, 3)
    return letter(a >> 2) .. letter((a & 3) << 4 | ((b or 0) >> 4))
        .. (b and letter((b & 15) << 2 | ((c or 0) >> 6)) or '=')
        .. (c and letter(c & 63) or '=')
end

function package.base64(bytes)
    local content, groups = bytes:gsub('(...)', encode_group)
    return groups * 3 == #bytes and content or content:sub(1, groups * 4) .. encode_group(bytes:sub(groups * 3 + 1))
end

function package.unbase64(value)
    if type(value) ~= 'string' or #value % 4 ~= 0 or not value:match('^[A-Za-z0-9+/]*=?=?$') then
        fail('invalid-baseline', 'Invalid base64')
    end
    return (value:gsub('(.)(.)(.)(.)', function(w, x, y, z)
        local a, b, c, d = lookup[w], lookup[x], lookup[y], lookup[z]
        if not a or not b or (not c and (d or b & 15 ~= 0)) or (c and not d and c & 3 ~= 0) then
            fail('invalid-baseline', 'Invalid base64 padding')
        end
        return string.char(a << 2 | b >> 4)
            .. (c and string.char((b & 15) << 4 | c >> 2) or '')
            .. (d and string.char((c & 3) << 6 | d) or '')
    end))
end

local function crc32(value)
    return zlib.crc32()(value)
end

local function find_end(bytes)
    for offset = #bytes - 21, math.max(1, #bytes - 65556), -1 do
        if bytes:sub(offset, offset + 3) == 'PK\5\6' then
            local disk, central_disk, local_count, count, size, location, comment =
                string.unpack('<I2I2I2I2I4I4I2', bytes, offset + 4)
            if offset + 21 + comment == #bytes then
                if disk ~= 0 or central_disk ~= 0 or local_count ~= count or location + size ~= offset - 1 then
                    fail('invalid-package', 'Invalid ZIP directory')
                end
                return count, location + 1, offset
            end
        end
    end
    fail('invalid-package', 'Missing ZIP directory')
end

local function read_directory(bytes)
    if #bytes > package.limit then fail('package-size') end
    local count, offset, finish = find_end(bytes)
    if count > package.entry_limit then fail('package-parts') end

    local entries, folded = {}, {}
    local total = 0
    for _ = 1, count do
        if offset + 45 >= finish or bytes:sub(offset, offset + 3) ~= 'PK\1\2' then
            fail('invalid-package', 'Invalid ZIP directory entry')
        end
        local flags, method, _, _, checksum, packed_size, size, name_size, extra, comment, disk, _, _, location =
            string.unpack('<I2I2I2I2I4I4I4I2I2I2I2I2I4I4', bytes, offset + 8)
        if offset + 46 + name_size + extra + comment > finish or disk ~= 0 or location >= offset - 1 then
            fail('invalid-package', 'ZIP entry exceeds directory bounds')
        end
        local name = bytes:sub(offset + 46, offset + 45 + name_size)
        total = total + size
        if folded[name:lower()] or total > package.expanded_limit then fail('package-parts') end
        if flags & 1 ~= 0 then fail('encrypted-package') end
        folded[name:lower()] = true
        entries[name] = { flags = flags, method = method, checksum = checksum, packed = packed_size, size = size,
                          offset = location + 1 }
        offset = offset + 46 + name_size + extra + comment
    end
    if offset ~= finish then fail('invalid-package', 'Incomplete ZIP directory') end
    return entries
end

function package.unzip(bytes)
    local entries = read_directory(bytes)
    local result = {}
    function result.has(name)
        return entries[name] ~= nil
    end
    function result.read(name)
        local entry = entries[name]
        if not entry then fail('missing-part', name) end
        local offset = entry.offset
        if bytes:sub(offset, offset + 3) ~= 'PK\3\4' then fail('invalid-package', name) end
        local flags, method = string.unpack('<I2I2', bytes, offset + 6)
        local name_size, extra = string.unpack('<I2I2', bytes, offset + 26)
        local name_pos = offset + 30
        local start = name_pos + name_size + extra
        local finish = start + entry.packed - 1
        if flags ~= entry.flags or method ~= entry.method or finish > #bytes or bytes:sub(name_pos, name_pos + name_size - 1) ~= name then
            fail('invalid-package', name)
        end
        local value
        if method == 0 then
            value = bytes:sub(start, finish)
        elseif method == 8 then
            local inflate = zlib.inflate(-15)
            local pieces, size, eof, consumed = {}, 0, false, 0
            for cursor = start, finish, 4096 do
                local piece
                piece, eof, consumed = inflate(bytes:sub(cursor, math.min(cursor + 4095, finish)))
                if not piece then fail('invalid-package', name) end
                size = size + #piece
                if size > entry.size then fail('package-parts') end
                pieces[#pieces + 1] = piece
                if eof then break end
            end
            if not eof or consumed ~= entry.packed then fail('invalid-package', name) end
            value = table.concat(pieces)
        else
            fail('invalid-package', 'Unsupported ZIP compression')
        end
        if #value ~= entry.size or crc32(value) ~= entry.checksum then fail('invalid-package', name) end
        return value
    end
    return result
end

function package.zip(parts)
    local files, central, names = {}, {}, {}
    for name in pairs(parts) do names[#names + 1] = name end
    table.sort(names)
    if #names > package.entry_limit then fail('package-parts') end
    local offset, expanded = 0, 0
    for _, name in ipairs(names) do
        local value = parts[name]
        expanded = expanded + #value
        if expanded > package.expanded_limit then fail('package-parts') end
        local packed = zlib.deflate(6, -15)(value, 'finish')
        local fields = string.pack('<I2I2I2I2I2I4I4I4I2I2', 20, 0, 8, 0, 33, crc32(value), #packed, #value, #name, 0)
        files[#files + 1] = 'PK\3\4' .. fields .. name .. packed
        central[#central + 1] = 'PK\1\2' .. string.pack('<I2', 20) .. fields .. string.pack('<I2I2I2I4I4', 0, 0, 0, 0, offset) .. name
        offset = offset + #files[#files]
        if offset > package.limit then fail('package-size') end
    end
    local directory = table.concat(central)
    local zip_end = 'PK\5\6' .. string.pack('<I2I2I2I2I4I4I2', 0, 0, #names, #names, #directory, offset, 0)
    local result = table.concat(files) .. directory .. zip_end
    if #result > package.limit then fail('package-size') end
    return result
end

function package.xml(bytes)
    local root, current, depth
    depth = 0
    local parser = expat.new({
        StartDoctypeDecl = function() fail('invalid-package', 'DOCTYPE is disallowed') end,
        StartElement = function(_, name, attrs)
            depth = depth + 1
            if depth > 128 then fail('invalid-package', 'XML nesting exceeds 128 levels') end
            local node = { name = name, attrs = attrs, link = current, children = {}, text = {} }
            if current then current.children[#current.children + 1] = node else root = node end
            current = node
        end,
        EndElement = function()
            depth = depth - 1
            current = current.link
        end,
        CharacterData = function(_, text)
            if current then current.text[#current.text + 1] = text end
        end,
    }, '|')
    local parsed, reason = parser:parse(bytes)
    if not parsed then fail('invalid-package', reason) end
    parsed, reason = parser:parse()
    if not parsed then fail('invalid-package', reason) end
    parser:close()
    return root
end

function package.children(node, ns, name)
    local matches, qualified = {}, ns .. '|' .. name
    for _, item in ipairs(node and node.children or {}) do
        if item.name == qualified then matches[#matches + 1] = item end
    end
    return matches
end

function package.child(node, ns, name)
    local qualified = ns .. '|' .. name
    for _, item in ipairs(node and node.children or {}) do
        if item.name == qualified then return item end
    end
end

function package.descendants(node, ns, name)
    local found, qualified = {}, ns .. '|' .. name
    local function visit(at)
        for _, item in ipairs(at.children) do
            if item.name == qualified then found[#found + 1] = item end
            visit(item)
        end
    end
    visit(node)
    return found
end

local function id(value)
    return type(value) == 'string' and value:match('^[A-Z0-9][A-Z0-9_./:%-]*$')
end

local function set(list)
    local result = {}
    for _, value in ipairs(list) do
        if result[value] then fail('invalid-baseline', 'Duplicate inventory item') end
        result[value] = true
    end
    return result
end

function package.baseline(payload)
    if #payload > package.expanded_limit then fail('baseline-size') end
    local value = package.json_object(payload)
    if math.type(value.version) ~= 'integer' or value.version ~= 1 then fail('unsupported-manifest-version') end
    local uuid = value.instance
    if type(uuid) ~= 'string' or #uuid ~= 36 or uuid:sub(9, 9) ~= '-' or uuid:sub(14, 14) ~= '-' or
        uuid:sub(19, 19) ~= '-' or uuid:sub(24, 24) ~= '-' or not uuid:gsub('-', ''):match('^[0-9A-F]+$') or
        #uuid:gsub('-', '') ~= 32 then fail('invalid-baseline', 'Invalid export instance') end
    if value.scope ~= 'complete' and value.scope ~= 'selected' then fail('invalid-baseline', 'Invalid scope') end
    local views = set(value.views)
    if not next(views) or #value.views > 2 or (#value.views == 1 and not (views.TABULAR or views.BUBBLE)) or
        (#value.views == 2 and not (views.TABULAR and views.BUBBLE)) then fail('invalid-baseline', 'Invalid views') end
    if type(value.positions) ~= 'table' or type(value.objects) ~= 'table' or type(value.pairs) ~= 'table' or not next(value.objects) then
        fail('invalid-baseline', 'Invalid position or object inventory')
    end

    local charts = {}
    for _, item in ipairs(value.charts) do
        if type(item.id) ~= 'string' or item.id == '' or charts[item.id] then fail('invalid-baseline', 'Invalid chart ID') end
        if item.encoding ~= 'base64' then fail('unsupported-baseline-encoding') end
        local bytes = package.unbase64(item.scjson)
        if package.digest(bytes) ~= item.digest then fail('chart-digest-mismatch', item.id) end
        package.json_object(bytes)
        charts[item.id] = bytes
    end
    if #value.roots == 0 then fail('invalid-baseline', 'Missing chart roots') end
    for root in pairs(set(value.roots)) do
        if not charts[root] then fail('invalid-baseline', 'Unknown root') end
    end
    for key in pairs(set(value.omitted or {})) do
        if not value.objects[key] or value.scope ~= 'selected' then fail('invalid-baseline', 'Invalid omission') end
    end
    for key, item in pairs(value.objects) do
        if not id(key) or not charts[item.chart] or not views[item.view] or not id(item.role) or not id(item.sheet) or
            type(item.host) ~= 'table' or not next(item.host) then fail('invalid-baseline', 'Invalid object ' .. key) end
        if item.pair then
            local pair = value.pairs[item.pair]
            if not pair or (pair[1] ~= key and pair[2] ~= key) then fail('invalid-baseline', 'Undeclared pair ' .. key) end
        end
    end
    for key, members in pairs(value.pairs) do
        if not id(key) or #members ~= 2 or members[1] == members[2] then fail('invalid-baseline', 'Invalid pair ' .. key) end
        local lhs, rhs = value.objects[members[1]], value.objects[members[2]]
        if not lhs or not rhs or lhs.chart ~= rhs.chart or lhs.view ~= rhs.view or lhs.sheet == rhs.sheet or
            lhs.pair ~= key or rhs.pair ~= key or not ((lhs.role == 'INPUT' and rhs.role == 'OUTPUT') or
            (lhs.role == 'OUTPUT' and rhs.role == 'INPUT')) then fail('invalid-baseline', 'Inconsistent pair ' .. key) end
    end
    return { manifest = value, payload = payload, digest = package.digest(payload), charts = charts }
end

function package.tags(baseline, key)
    local object = baseline.manifest.objects[key]
    if not object then fail('unknown-object', key) end
    local tags = { SCJSON_INSTANCE = baseline.manifest.instance, SCJSON_BASELINE = baseline.digest, SCJSON_OBJECT = key,
                   SCJSON_VIEW = object.view, SCJSON_SHEET = object.sheet, SCJSON_ROLE = object.role }
    if object.pair then tags.SCJSON_PAIR = object.pair end
    return tags
end

local function relationship_part(part)
    local folder, name = part:match('^(.*[/])([^/]+)$')
    return (folder or '') .. '_rels/' .. (name or part) .. '.rels'
end

local function relationships(zip, owner)
    local name = relationship_part(owner)
    if not zip.has(name) then return {} end
    local tree = package.xml(zip.read(name))
    if tree.name ~= package.rel .. '|Relationships' then fail('invalid-relationships', name) end
    local result = {}
    for _, relation in ipairs(package.children(tree, package.rel, 'Relationship')) do
        local attrs = relation.attrs
        if not attrs.Id or result[attrs.Id] then fail('invalid-relationships', name) end
        result[attrs.Id] = attrs
    end
    return result
end

local function target_path(owner, url)
    if type(url) ~= 'string' or url:find('[:?#]') or url:sub(1, 2) == '//' or url:gsub('%%[0-9A-Fa-f][0-9A-Fa-f]', ''):find('%%') then
        fail('invalid-relationship-target', url)
    end
    local path = url:gsub('%%([0-9A-Fa-f][0-9A-Fa-f])', function(s) return string.char(tonumber(s, 16)) end)
    if path == '' or path:find('[\\%c]') then fail('invalid-relationship-target', url) end
    if path:sub(1, 1) ~= '/' then path = (owner:match('^(.*/)') or '') .. path end
    local segments = {}
    for piece in path:gmatch('[^/]+') do
        if piece == '..' then
            if #segments == 0 then fail('invalid-relationship-target', url) end
            segments[#segments] = nil
        elseif piece ~= '.' then
            segments[#segments + 1] = piece
        end
    end
    if #segments == 0 then fail('invalid-relationship-target', url) end
    return table.concat(segments, '/')
end

local function related(zip, owner, rels, rid, kind)
    local entry = rels[rid]
    if not entry or entry.Type ~= package.r .. '/' .. kind or (entry.TargetMode and entry.TargetMode ~= 'Internal') then
        fail('invalid-relationship', owner .. ':' .. tostring(rid))
    end
    local path = target_path(owner, entry.Target)
    if not zip.has(path) then fail('missing-part', path) end
    return path
end

local rid = package.r .. '|id'
local p = package.p
local function attached(zip, owner, rels, root)
    local found
    for _, carrier in ipairs(package.children(package.child(root, p, 'custDataLst'), p, 'custData')) do
        local part = related(zip, owner, rels, carrier.attrs[rid], 'customXml')
        local tree = package.xml(zip.read(part))
        if tree.name == package.baseline_ns .. '|baseline' then
            if found then fail('multiple-baselines') end
            if tree.attrs.version ~= '1' or tree.attrs.encoding ~= 'base64' or #tree.children > 0 then
                fail('unsupported-baseline-version')
            end
            local payload = package.unbase64(table.concat(tree.text))
            if package.digest(payload) ~= tree.attrs.sha256 then fail('baseline-digest-mismatch') end
            found = package.baseline(payload)
        end
    end
    return found
end

local function binding(zip, baseline, properties, slide, rels, bindings, sheets)
    local tag = package.child(package.child(properties, p, 'custDataLst'), p, 'tags')
    if not tag then return end
    local tree = package.xml(zip.read(related(zip, slide, rels, tag.attrs[rid], 'tags')))
    local actual, count, all_names = {}, 0, {}
    for _, item in ipairs(package.children(tree, p, 'tag')) do
        local name = item.attrs.name
        if not name or all_names[name] then fail('object-identity-mismatch', name) end
        all_names[name] = true
        if name:sub(1, 7) == 'SCJSON_' then
            count = count + 1
            actual[name] = item.attrs.val
        end
    end
    if count == 0 then return end
    local key = actual.SCJSON_OBJECT or ''
    if actual.SCJSON_INSTANCE ~= baseline.manifest.instance then fail('export-instance-mismatch', key) end
    if actual.SCJSON_BASELINE ~= baseline.digest then fail('baseline-digest-mismatch', key) end
    if bindings[key] then fail('duplicate-object', key) end
    for name, value in pairs(package.tags(baseline, key)) do
        if actual[name] ~= value then fail('object-identity-mismatch', key) end
        count = count - 1
    end
    if count ~= 0 then fail('object-identity-mismatch', key) end
    local item = baseline.manifest.objects[key]
    local sheet = table.concat({ item.chart, item.view, item.sheet }, '\0')
    if sheets[sheet] and sheets[sheet] ~= slide then fail('split-sheet', item.sheet) end
    sheets[sheet] = slide
    local shape_id = package.child(properties.link, p, 'cNvPr')
    if not shape_id or not shape_id.attrs.id or shape_id.attrs.id == '' then fail('missing-shape-id', key) end
    bindings[key] = { slide = slide, node = properties.link.link }
end

function package.inspect(data, supplied, selection)
    local zip = package.unzip(data)
    local top = relationships(zip, '')
    local root
    for key, rel in pairs(top) do
        if rel.Type == package.r .. '/officeDocument' then
            if root then fail('missing-presentation') end
            root = related(zip, '', top, key, 'officeDocument')
        end
    end
    if not root then fail('missing-presentation') end
    local tree = package.xml(zip.read(root))
    if tree.name ~= p .. '|presentation' then fail('missing-presentation') end
    local rels = relationships(zip, root)
    local carrier = attached(zip, root, rels, tree)
    if carrier and supplied and carrier.payload ~= supplied.payload then fail('baseline-digest-mismatch') end
    if not carrier and not (supplied and selection) then fail('matching-baseline-required') end
    local baseline = carrier or supplied
    local bindings, sheets = {}, {}
    for _, slide in ipairs(package.children(package.child(tree, p, 'sldIdLst'), p, 'sldId')) do
        local part = related(zip, root, rels, slide.attrs[rid], 'slide')
        local slide_rels = relationships(zip, part)
        for _, properties in ipairs(package.descendants(package.xml(zip.read(part)), p, 'nvPr')) do
            binding(zip, baseline, properties, part, slide_rels, bindings, sheets)
        end
    end
    local omitted = set(baseline.manifest.omitted or {})
    local required = selection and set(selection) or {}
    if selection and not next(required) then fail('empty-selection') end
    if not selection then
        for key in pairs(baseline.manifest.objects) do
            if not omitted[key] then required[key] = true end
        end
    end
    for key in pairs(required) do
        if not bindings[key] or omitted[key] then fail('requested-scope-mismatch', key) end
    end
    for key in pairs(bindings) do
        if not required[key] then fail('requested-scope-mismatch', key) end
    end
    return { baseline = baseline, scope = selection and 'selected' or baseline.manifest.scope,
             bindings = bindings, attached = carrier ~= nil }
end

return package
