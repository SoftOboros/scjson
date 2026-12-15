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

describe('processor alias', function()
    it('omits scxml on send and invoke only', function()
        local scjson = require('scjson')
        local lom = require('lxp.lom')
        local wire = scjson.xml_to_json([[<scxml xmlns="http://www.w3.org/2005/07/scxml"><state>
            <onentry><send type="scxml"/><send typeexpr="p"/><send type="x-host"/>
            <assign location="v" type="replacechildren"/></onentry>
            <invoke type="scxml"/><invoke typeexpr="q"/><invoke type="urn:processor"/>
        </state></scxml>]])
        local root = assert(lom.parse(scjson.json_to_xml(wire)))
        local actions = { send = {}, invoke = {}, assign = {} }
        local function visit(node)
            if actions[node.tag] then table.insert(actions[node.tag], node.attr) end
            for _, child in ipairs(node) do
                if type(child) == 'table' then visit(child) end
            end
        end
        visit(root)
        for _, kind in ipairs({'send', 'invoke'}) do
            local items = actions[kind]
            assert.are.equal(3, #items)
            assert.is_nil(items[1].type)
            assert.is_nil(items[2].type)
            assert.are.equal(kind == 'send' and 'p' or 'q', items[2].typeexpr)
            assert.are.equal(kind == 'send' and 'x-host' or 'urn:processor', items[3].type)
        end
        assert.are.equal('replacechildren', actions.assign[1].type)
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

describe('child order', function()
    local scjson = require('scjson')
    local json = require('dkjson')

    it('retains nested sequences and repeated branch payloads', function()
        local xml = [[<scxml><parallel><parallel id='p'/><state id='s'/></parallel><final/><state><onentry><if cond='a'><raise event='a'/><elseif cond='b'/><log/><elseif cond='c'/><else/><raise event='z'/></if></onentry></state></scxml>]]
        local wire = scjson.xml_to_json(xml)
        local root = json.decode(wire)
        assert.are.equal('parallel,final,state', table.concat(root.state_order, ','))
        assert.are.equal('parallel,state', table.concat(root.parallel[1].region_order, ','))
        local branch = root.state[1].onentry[1].if_value[1]
        assert.are.equal(2, #branch['elseif'])
        assert.are.equal('raise,elseif,log,elseif,else,raise', table.concat(branch.execution_order, ','))
        local back = scjson.json_to_xml(wire)
        assert.is_nil(back:find('_order'))
        assert.are.equal(wire, scjson.xml_to_json(back))
    end)

    it('uses structural fallback and stable send grouping regardless of key order', function()
        local a = '{"final":[{}],"state":[{"id":"a"}]}'
        local b = '{"state":[{"id":"a"}],"final":[{}]}'
        local xml = scjson.json_to_xml(a)
        assert.are.equal(xml, scjson.json_to_xml(b))
        assert.is_true(xml:find('<state') < xml:find('<final'))
        local wire = '{"state":[{"id":"a"}],"final":[{}],"state_order":["final","state"]}'
        xml = scjson.json_to_xml(wire)
        assert.is_true(xml:find('<final') < xml:find('<state'))
        xml = scjson.json_to_xml('{"send":[{"content":[{"expr":"b"}],"param":[{"name":"a"}]}]}')
        assert.is_true(xml:find('<param') < xml:find('<content'))
        assert.is_nil(scjson.json_to_xml('{"state_order":[]}'):find('_order'))
    end)

    it('preserves expanded extension names alongside native actions', function()
        local xml = [[<scxml xmlns:x="urn:test"><onentry><x:log/><raise event="e"/><x:log/></onentry></scxml>]]
        local wire = scjson.xml_to_json(xml)
        local entry = json.decode(wire).onentry[1]
        assert.are.equal('{urn:test}log,raise,{urn:test}log', table.concat(entry.execution_order, ','))
        local back = scjson.json_to_xml(wire)
        assert.is.truthy(back:find('<log xmlns="urn:test"'))
        assert.are.equal(wire, scjson.xml_to_json(back))
    end)

    it('rejects malformed order before pruning', function()
        for _, bad in ipairs({
            '{"state_order":null}',
            '{"state_order":""}',
            '{"state_order":[null]}',
            '{"region_order":[]}',
            '{"state_order":["other"]}',
            '{"state_order":[],"state":[{}]}',
            '{"state_order":["final","final"],"final":[{}]}',
            '{"parallel":[{"region_order":["final"],"final":[{}]}]}',
            '{"onentry":[{"execution_order":["else"],"else_value":{}}]}',
            '{"if_value":[{"execution_order":["else","elseif"],"else_value":{},"elseif":{}}]}',
            '{"if_value":[{"else_value":[{},{}]}]}',
            '{"state_order":{}}'
        }) do
            assert.has_error(function() scjson.json_to_xml(bad) end)
        end
    end)
end)

describe('documentation and XInclude', function()
    local scjson = require('scjson')
    local json = require('dkjson')
    local lom = require('lxp.lom')

    it('attaches ordered comments to each occurrence', function()
        for _, omit in ipairs({true, false}) do
            local wire = scjson.xml_to_json([[<!--root--><scxml><!-- first --><!--second--><state id="s"><!-- a --><onentry><!-- b --><log/><raise event="next"/><!-- c --><log/></onentry><!-- tail --></state><script><!--ignore-->run()</script></scxml><!--after-->]], omit)
            local obj = json.decode(wire)
            assert.are.equal('root,after', table.concat(obj.help_text, ','))
            assert.are.equal('first,second,tail', table.concat(obj.state[1].help_text, ','))
            assert.are.equal('c', obj.state[1].onentry[1].log[2].help_text[1])
            assert.is_nil(wire:find('ignore'))
            local xml = scjson.json_to_xml(wire, omit)
            assert.is_nil(xml:find('help_text'))
            local _, count = xml:gsub('<!%-%-', '')
            assert.are.equal(8, count)
        end
    end)

    it('preserves inline chart documentation through two passes', function()
        local xml = [[<scxml><state id="s"><invoke><content><!--chart--><scxml><!--inner--><final id="f"/></scxml><!--wrapper--></content></invoke></state></scxml>]]
        for _ = 1, 2 do
            xml = scjson.json_to_xml(scjson.xml_to_json(xml))
            local compact = xml:gsub('%s+', '')
            for _, pair in ipairs({'<!--wrapper--><content', '<!--chart--><scxml', '<!--inner--><final'}) do
                assert.is.truthy(compact:find(pair, 1, true))
            end
            local _, count = xml:gsub('<!%-%-', '')
            assert.are.equal(3, count)
        end
    end)

    it('validates and repairs help text before emission', function()
        for _, bad in ipairs({'null', '[null]', '"bad"', '{}'}) do
            assert.has_error(function() scjson.json_to_xml('{"help_text":' .. bad .. '}') end)
        end
        local xml = scjson.json_to_xml('{"help_text":["a--b-"]}')
        assert.is.truthy(xml:find('<!--a- -b- -->', 1, true))
    end)

    it('retains the chart, expanded include names and fallback subtree', function()
        local wire = scjson.xml_to_json([[<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:i="http://www.w3.org/2001/XInclude"><i:include href="missing.xml"><i:fallback><state id="f"/></i:fallback></i:include><i:include href="second.xml"/></scxml>]])
        local obj = json.decode(wire)
        assert.are.equal('{http://www.w3.org/2001/XInclude}include', obj.other_element[1].qname)
        assert.are.equal(2, #obj.other_element)
        local xml = scjson.json_to_xml(wire)
        local chart = assert(lom.parse(xml))
        assert.are.equal('scxml', chart.tag)
        assert.is.truthy(xml:find('<fallback xmlns="http://www.w3.org/2001/XInclude"', 1, true))
        assert.is.truthy(xml:find('id="f"', 1, true))
    end)
end)
