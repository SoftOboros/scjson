-- Part of the scjson project. Licensed under the BSD 1-Clause License.

local lfs = require('lfs')
local package = require('pptx.package')
local cli = {}

local function read(path, limit)
    local file, reason = io.open(path, 'rb')
    if not file then package.fail('file-read', reason) end
    local content = file:read((limit or package.limit) + 1) or ''
    file:close()
    if #content > (limit or package.limit) then package.fail('file-size', path) end
    return content
end

local function write(path, bytes)
    if not path then return end
    local temporary = path .. '.scjson-' .. package.uuid()
    local file, reason = io.open(temporary, 'wb')
    if not file then package.fail('file-write', reason) end
    local ok, message = file:write(bytes)
    local closed, close_reason = file:close()
    if ok and closed then ok, message = os.rename(temporary, path) end
    if not ok or not closed then
        os.remove(temporary)
        package.fail('file-write', message or close_reason)
    end
end

local function path_key(path)
    local posix = path:gsub('\\', '/')
    if not posix:match('^/') and not posix:match('^%a:/') then posix = lfs.currentdir():gsub('\\', '/') .. '/' .. posix end
    local parts = {}
    for part in posix:gmatch('[^/]+') do
        if part == '..' then
            parts[#parts] = nil
        elseif part ~= '.' then
            parts[#parts + 1] = part
        end
    end
    local key = table.concat(parts, '/')
    if posix:match('^%a:/') then key = key:lower() end
    return key
end

local function distinct(inputs, outputs)
    local paths, file_ids = {}, {}
    local function add(path, output)
        local key = path_key(path)
        local attrs = lfs.attributes(path)
        local file_id = attrs and attrs.ino and attrs.ino ~= 0 and tostring(attrs.dev) .. ':' .. tostring(attrs.ino) or nil
        if output and (paths[key] or (file_id and file_ids[file_id])) then
            package.fail('invalid-options', 'Input and output paths must be distinct')
        end
        paths[key] = true
        if file_id then file_ids[file_id] = true end
    end
    for _, path in pairs(inputs) do add(path, false) end
    for _, path in pairs(outputs) do add(path, true) end
end

local function usage(action)
    if action == 'export' then
        print('Usage: scjson pptx export INPUT --view tabular|bubble|both -o OUTPUT [--baseline-out PATH]')
    elseif action == 'import' then
        print('Usage: scjson pptx import INPUT [-o OUTPUT] [--review PATH] [--accept INDEX | --accept-all]')
        print('       [--baseline PATH --current PATH --select OBJECT ...]')
    else
        print('Usage: scjson pptx <export|import> [options] INPUT')
    end
end

local function parse(argv, action)
    local opts = { view = 'both', accept = package.array(), select = package.array() }
    local flags = { ['-o'] = 'output', ['--output'] = 'output' }
    if action == 'export' then
        flags['--view'], flags['--baseline-out'] = 'view', 'baseline_out'
    else
        flags['--review'], flags['--baseline'], flags['--current'] = 'review', 'baseline', 'current'
        flags['--accept'], flags['--select'] = 'accept', 'select'
    end
    local i = 3
    while i <= #argv do
        local arg = argv[i]
        if arg == '-h' or arg == '--help' then return nil end
        if arg == '--accept-all' and action == 'import' then
            opts.accept_all = true
        elseif flags[arg] then
            local option = flags[arg]
            i = i + 1
            local value = argv[i]
            if not value or value:sub(1, 2) == '--' then package.fail('invalid-options', arg .. ' requires a value') end
            if option == 'accept' then
                local index = tonumber(value)
                if not value:match('^%d+$') or not index or math.type(index) ~= 'integer' or index < 1 then
                    package.fail('invalid-options', 'Change indices start at 1')
                end
                opts.accept[#opts.accept + 1] = index
            elseif option == 'select' then
                opts.select[#opts.select + 1] = value
            else
                opts[option] = value
            end
        elseif arg:sub(1, 1) == '-' or opts.input then
            package.fail('invalid-options', arg)
        else
            opts.input = arg
        end
        i = i + 1
    end
    if not opts.input then package.fail('invalid-options', 'Expected a single input file') end
    return opts
end

local function export(opts)
    if not opts.output then package.fail('invalid-options', 'Export requires --output') end
    if opts.view ~= 'both' and opts.view ~= 'bubble' and opts.view ~= 'tabular' then package.fail('invalid-options', 'Unsupported view') end
    distinct({ opts.input }, { opts.output, opts.baseline_out })
    local data, baseline = require('pptx.render').export(read(opts.input), opts.view)
    write(opts.output, data)
    write(opts.baseline_out, baseline)
end

local function import(opts)
    if not (opts.output or opts.review) then package.fail('invalid-options', 'Choose --output or --review') end
    if #opts.accept > 0 and opts.accept_all then package.fail('invalid-options', 'Choose --accept or --accept-all') end
    if (#opts.accept > 0 or opts.accept_all) and not opts.output then
        package.fail('invalid-options', 'Accepting edits requires --output')
    end
    distinct({ opts.input, opts.baseline, opts.current }, { opts.output, opts.review })
    local baseline = opts.baseline and package.baseline(read(opts.baseline, package.expanded_limit)) or nil
    local inspection = package.inspect(read(opts.input), baseline, #opts.select > 0 and opts.select or nil)
    local roots = inspection.baseline.manifest.roots
    if #roots ~= 1 then package.fail('invalid-options', 'The CLI requires a single root chart') end

    local original = inspection.baseline.charts[roots[1]]
    local current = opts.current and read(opts.current) or nil
    local report, apply = require('pptx.layout').review(inspection, roots[1], package.json_object(original),
                                                       current and package.json_object(current) or nil)
    if opts.accept_all then
        for _, change in ipairs(report.changes) do opts.accept[#opts.accept + 1] = change.id end
    end
    for _, index in ipairs(opts.accept) do
        if index > #report.changes then package.fail('invalid-options', 'The selected change is absent from this review') end
    end
    local payload = #opts.accept > 0 and (package.encode_json(apply(opts.accept)) .. '\n') or (current or original)
    write(opts.review, package.encode_json(report) .. '\n')
    write(opts.output, payload)
    for _, warning in ipairs(report.diagnostics) do io.stderr:write(tostring(warning), '\n') end
end

function cli.run(argv)
    local ok, message = pcall(function()
        local action = argv[2]
        if not action or action == '--help' or action == '-h' then
            usage()
            return
        end
        if action ~= 'export' and action ~= 'import' then package.fail('invalid-options', action) end
        local opts = parse(argv, action)
        if not opts then
            usage(action)
        elseif action == 'export' then
            export(opts)
        else
            import(opts)
        end
    end)
    if not ok then
        io.stderr:write(tostring(message), '\n')
        return 1
    end
    return 0
end

return cli
