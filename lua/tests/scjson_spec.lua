--[[
Agent Name: lua-cli-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
]]

describe('cli', function()
    package.path = 'lua/?.lua;' .. package.path
    local scjson = require('scjson')

    it('converts xml to json with defaults', function()
        local xml = '<scxml xmlns="http://www.w3.org/2005/07/scxml"/>'
        local j = scjson.xml_to_json(xml)
        local data = require("dkjson").decode(j)
        assert.are.equal(1.0, data.version)
        assert.are.equal('null', data.datamodel_attribute)
    end)

    it('roundtrips json and xml', function()
        local obj = { version = 1.0, datamodel_attribute = 'null', state = { id = 'a' } }
        local json_str = require('dkjson').encode(obj)
        local xml = scjson.json_to_xml(json_str)
        assert.is.truthy(xml:find('<scxml'))
        local back = scjson.xml_to_json(xml)
        assert.is.truthy(back:find('"state"'))
    end)
end)

describe('send delay', function()
    local scjson = require('scjson')
    local json = require('dkjson')
    local lom = require('lxp.lom')

    -- Decode with a null sentinel so an inserted null cannot pass for absence.
    local function convert(body, omit)
        local xml = '<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0">'
            .. '<state id="s">' .. body .. '</state></scxml>'
        return json.decode(scjson.xml_to_json(xml, omit), 1, json.null)
    end

    local function exported(doc)
        local root = assert(lom.parse(scjson.json_to_xml(json.encode(doc))))
        local sends = {}
        local function visit(node)
            if node.tag == 'send' then table.insert(sends, node.attr) end
            for _, child in ipairs(node) do
                if type(child) == 'table' then visit(child) end
            end
        end
        visit(root)
        assert.are.equal(1, #sends)
        return sends[1]
    end

    for _, case in ipairs({
        {'<onentry>%s</onentry>', 'onentry'},
        {'<onexit>%s</onexit>', 'onexit'},
        {'<transition event="go">%s</transition>', 'transition'},
        {'<onentry><if cond="true">%s</if></onentry>', 'onentry', 'if_value'},
        {'<onentry><foreach array="items" item="i">%s</foreach></onentry>', 'onentry', 'foreach'},
    }) do
        it('omits an absent delay in ' .. case[1], function()
            local doc = convert(case[1]:format('<send event="e"/>'))
            local parent = doc.state[1][case[2]][1]
            if case[3] then parent = parent[case[3]][1] end
            assert.are.equal('e', parent.send[1].event)
            assert.is_nil(parent.send[1].delay)
            assert.is_nil(exported(doc).delay)
        end)
    end

    for _, pair in ipairs({
        {'eventexpr', 'name'}, {'target', '#_internal'}, {'target', '_internal'}, {'delayexpr', 'timer'},
    }) do
        local key, value = pair[1], pair[2]
        it('keeps ' .. key .. '=' .. value .. ' without a delay', function()
            local event = key == 'eventexpr' and '' or 'event="e" '
            for _, omit in ipairs({true, false}) do
                local doc = convert(('<onentry><send %s%s="%s"/></onentry>'):format(event, key, value), omit)
                local send = doc.state[1].onentry[1].send[1]
                assert.are.equal(value, send[key])
                assert.is_nil(send.delay)
                local attrs = exported(doc)
                assert.are.equal(value, attrs[key])
                assert.is_nil(attrs.delay)
            end
        end)
    end

    for _, value in ipairs({'0s', '2s', '500ms', '', '  '}) do
        it('retains the exact authored string "' .. value .. '"', function()
            local doc = convert('<onentry><send event="e" delay="' .. value .. '"/></onentry>')
            assert.are.equal(value, doc.state[1].onentry[1].send[1].delay)
            assert.are.equal(value, exported(doc).delay)
        end)
    end

    it('exports null without a delay attribute', function()
        local doc = convert('<onentry><send event="e"/></onentry>')
        doc.state[1].onentry[1].send[1].delay = json.null
        assert.is_nil(exported(doc).delay)
    end)
end)
