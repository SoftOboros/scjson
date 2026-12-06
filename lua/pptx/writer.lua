-- Part of the scjson project. Licensed under the BSD 1-Clause License.

local package = require('pptx.package')
local writer = {}
local P, A, R = package.p, package.a, package.r
local PREFIXES = ('xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"'):format(P, A, R)
local CONTENT = 'application/vnd.openxmlformats-officedocument.presentationml'
local TABLE_URI = 'http://schemas.openxmlformats.org/drawingml/2006/table'
local GROUP = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    .. '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
local COLOR_MAP = '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    .. 'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
local MASTER_MAPPING = '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'

local function escape(text)
    local value = tostring(text or ''):gsub('[%z\1-\8\11\12\14-\31]', '')
    return (value:gsub('&', '&amp;'):gsub('<', '&lt;'):gsub('>', '&gt;'):gsub('"', '&quot;'):gsub('\r', '&#13;'))
end

local function emu(value)
    return math.floor(value * 9525 + 0.5)
end

local function transform(prefix, bounds, rotation)
    local x, y, w, h = table.unpack(bounds)
    local attrs = rotation and rotation ~= 0 and (' rot="%d"'):format(math.floor(rotation % 360 * 60000 + 0.5)) or ''
    return ('<%s:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></%s:xfrm>'):format(
        prefix, attrs, emu(x + 50), emu(y + 80), emu(w), emu(h), prefix)
end

local function text(prefix, caption, size, alignment)
    return ('<%s:txBody><a:bodyPr wrap="square" anchor="ctr" lIns="24000" rIns="24000" tIns="14000" bIns="14000"/>'
        .. '<a:lstStyle/><a:p><a:pPr algn="%s"/><a:r><a:rPr lang="en-US" sz="%d"/><a:t>%s</a:t></a:r></a:p></%s:txBody>'):format(
            prefix, alignment or 'l', size, escape(caption), prefix)
end

local function rgb(fill)
    return ('<a:solidFill><a:srgbClr val="%s"/></a:solidFill>'):format(fill)
end

local function brush(fill)
    if not fill then return '<a:noFill/><a:ln><a:noFill/></a:ln>' end
    return rgb(fill) .. '<a:ln w="12700">' .. rgb('486980') .. '</a:ln>'
end

local GEOMETRY = '<a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="l" t="t" r="r" b="b"/>'

local function shape(mark, properties)
    local kind = ({ STATE = 'roundRect', OUTPUT = 'homePlate' })[mark.role] or 'rect'
    local geometry = ('<a:prstGeom prst="%s"><a:avLst/></a:prstGeom>'):format(kind)
    if mark.role == 'INPUT' then
        geometry = '<a:custGeom>' .. GEOMETRY .. '<a:pathLst><a:path w="1000" h="1000">'
            .. '<a:moveTo><a:pt x="0" y="500"/></a:moveTo><a:lnTo><a:pt x="240" y="0"/></a:lnTo>'
            .. '<a:lnTo><a:pt x="1000" y="0"/></a:lnTo><a:lnTo><a:pt x="1000" y="1000"/></a:lnTo>'
            .. '<a:lnTo><a:pt x="240" y="1000"/></a:lnTo><a:close/></a:path></a:pathLst></a:custGeom>'
    end
    local caption = mark.role == 'FRAME' and '' or text('p', mark.caption, mark.role == 'TITLE' and 2000 or 1200,
                                                        mark.role == 'STATE' and 'ctr' or 'l')
    return '<p:sp><p:nvSpPr>' .. properties .. '</p:nvSpPr><p:spPr>' .. transform('a', mark.bounds, mark.rotation)
        .. geometry .. brush(mark.fill) .. '</p:spPr>' .. caption .. '</p:sp>'
end

local function grid(mark, properties)
    local grid = mark.grid
    local columns, rows = {}, {}
    for i, width in ipairs(grid.widths) do columns[i] = ('<a:gridCol w="%d"/>'):format(emu(width)) end
    for i, row in ipairs(grid.rows) do
        local fill = i == 1 and 'D9EAF5' or (i % 2 == 0 and 'FFFFFF' or 'F0F6FA')
        local cells = {}
        for j, value in ipairs(row) do
            cells[j] = '<a:tc>' .. text('a', value, 1050) .. '<a:tcPr>' .. rgb(fill) .. '</a:tcPr></a:tc>'
        end
        rows[i] = ('<a:tr h="%d">%s</a:tr>'):format(emu(grid.heights[i]), table.concat(cells))
    end
    return '<p:graphicFrame><p:nvGraphicFramePr>' .. properties .. '</p:nvGraphicFramePr>' .. transform('p', mark.bounds)
        .. '<a:graphic><a:graphicData uri="' .. TABLE_URI .. '"><a:tbl><a:tblPr/><a:tblGrid>' .. table.concat(columns)
        .. '</a:tblGrid>' .. table.concat(rows) .. '</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
end

local function route(mark, properties)
    local x, y, w, h = table.unpack(mark.bounds)
    local commands = {}
    for i, command in ipairs(mark.path) do
        local points = {}
        for j, point in ipairs(command.points) do
            points[j] = ('<a:pt x="%d" y="%d"/>'):format(emu(point[1] - x), emu(point[2] - y))
        end
        commands[i] = ('<a:%s>%s</a:%s>'):format(command.kind, table.concat(points), command.kind)
    end
    return '<p:sp><p:nvSpPr>' .. properties .. '</p:nvSpPr><p:spPr>' .. transform('a', mark.bounds)
        .. '<a:custGeom>' .. GEOMETRY .. ('<a:pathLst><a:path w="%d" h="%d" fill="none">'):format(emu(w), emu(h))
        .. table.concat(commands) .. '</a:path></a:pathLst></a:custGeom><a:noFill/><a:ln w="15875">'
        .. rgb('486980') .. '<a:tailEnd type="triangle"/></a:ln></p:spPr></p:sp>'
end

local function native(mark, id, tag, link)
    local name = escape(mark.key or mark.role)
    local click = link and ('<a:hlinkClick r:id="%s" action="ppaction://hlinksldjump"/>'):format(link) or ''
    local tag_ref = tag and ('<p:custDataLst><p:tags r:id="%s"/></p:custDataLst>'):format(tag) or ''
    local additional = mark.grid and '<p:cNvGraphicFramePr/>' or '<p:cNvSpPr/>'
    local properties = ('<p:cNvPr id="%d" name="%s">%s</p:cNvPr>%s<p:nvPr>%s</p:nvPr>'):format(
        id, name, click, additional, tag_ref)
    if mark.grid then return grid(mark, properties) end
    if mark.path then return route(mark, properties) end
    return shape(mark, properties)
end

local function theme()
    local colors = { 'dk1', 'lt1', 'dk2', 'lt2', 'accent1', 'accent2', 'accent3', 'accent4',
                     'accent5', 'accent6', 'hlink', 'folHlink' }
    local palette = { '000000', 'FFFFFF', '243753', 'EFF4FE', '486980', '518B78', 'C17648', '8A6A8A',
                      '497A9C', 'BB9447', '0563C1', '954F72' }
    local scheme = {}
    for i, role in ipairs(colors) do scheme[i] = ('<a:%s><a:srgbClr val="%s"/></a:%s>'):format(role, palette[i], role) end
    local faces = {}
    for i, slot in ipairs({ 'majorFont', 'minorFont' }) do
        faces[i] = ('<a:%s><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:%s>'):format(slot, slot)
    end
    local fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    local lines = {}
    for i, width in ipairs({ 6350, 12700, 19050 }) do
        lines[i] = ('<a:ln w="%d">%s<a:prstDash val="solid"/></a:ln>'):format(width, fill)
    end
    return ('<a:theme xmlns:a="%s" name="scjson"><a:themeElements><a:clrScheme name="scjson">'):format(A)
        .. table.concat(scheme) .. '</a:clrScheme><a:fontScheme name="scjson">' .. table.concat(faces)
        .. '</a:fontScheme><a:fmtScheme name="scjson"><a:fillStyleLst>' .. fill:rep(3)
        .. '</a:fillStyleLst><a:lnStyleLst>' .. table.concat(lines) .. '</a:lnStyleLst><a:effectStyleLst>'
        .. ('<a:effectStyle><a:effectLst/></a:effectStyle>'):rep(3) .. '</a:effectStyleLst><a:bgFillStyleLst>'
        .. fill:rep(3) .. '</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>'
end

local function relationships(entries)
    local body = {}
    for i, entry in ipairs(entries) do
        body[i] = ('<Relationship Id="rId%d" Type="%s/%s" Target="%s"/>'):format(i, R, entry[1], escape(entry[2]))
    end
    return ('<Relationships xmlns="%s">%s</Relationships>'):format(package.rel, table.concat(body))
end

local function template(add)
    local tree = '<p:spTree>' .. GROUP .. '</p:spTree>'
    local master = ('<p:sldMaster %s><p:cSld name="scjson">%s</p:cSld>%s'):format(PREFIXES, tree, COLOR_MAP)
        .. '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        .. '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'
    add('ppt/slideMasters/slideMaster1.xml', master, CONTENT .. '.slideMaster+xml')
    add('ppt/slideMasters/_rels/slideMaster1.xml.rels', relationships({
        { 'slideLayout', '../slideLayouts/slideLayout1.xml' }, { 'theme', '../theme/theme1.xml' },
    }))
    local layout = ('<p:sldLayout %s type="blank" preserve="1"><p:cSld name="Blank">%s</p:cSld>%s</p:sldLayout>'):format(
        PREFIXES, tree, MASTER_MAPPING)
    add('ppt/slideLayouts/slideLayout1.xml', layout, CONTENT .. '.slideLayout+xml')
    add('ppt/slideLayouts/_rels/slideLayout1.xml.rels', relationships({ { 'slideMaster', '../slideMasters/slideMaster1.xml' } }))
    add('ppt/theme/theme1.xml', theme(), 'application/vnd.openxmlformats-officedocument.drawingml.theme+xml')
end

function writer.write(sheets, baseline)
    local parts, types = {}, {}
    local function add(path, xml, content)
        parts[path] = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' .. xml
        if content then types[#types + 1] = ('<Override PartName="/%s" ContentType="%s"/>'):format(path, content) end
    end
    template(add)
    local indices, slide_ids = {}, {}
    local pres_rels = { { 'slideMaster', 'slideMasters/slideMaster1.xml' }, { 'customXml', '../customXml/item1.xml' } }
    for i, sheet in ipairs(sheets) do indices[sheet.id] = i end
    local counter = 0
    for i, sheet in ipairs(sheets) do
        local entries, shapes = { { 'slideLayout', '../slideLayouts/slideLayout1.xml' } }, {}
        for position, mark in ipairs(sheet.marks) do
            local tag, link
            if mark.key then
                counter = counter + 1
                local part = ('tag%d.xml'):format(counter)
                tag = 'rId' .. (#entries + 1)
                entries[#entries + 1] = { 'tags', '../tags/' .. part }
                local fields = {}
                for name, value in pairs(package.tags(baseline, mark.key)) do
                    fields[#fields + 1] = ('<p:tag name="%s" val="%s"/>'):format(name, escape(value))
                end
                table.sort(fields)
                add('ppt/tags/' .. part, ('<p:tagLst xmlns:p="%s">%s</p:tagLst>'):format(P, table.concat(fields)),
                    CONTENT .. '.tags+xml')
            end
            if mark.destination then
                link = 'rId' .. (#entries + 1)
                entries[#entries + 1] = { 'slide', ('slide%d.xml'):format(indices[mark.destination]) }
            end
            shapes[position] = native(mark, position + 1, tag, link)
        end
        local slide = ('<p:sld %s><p:cSld name="%s"><p:spTree>%s%s</p:spTree></p:cSld>%s</p:sld>'):format(
            PREFIXES, escape(sheet.title), GROUP, table.concat(shapes), MASTER_MAPPING)
        add(('ppt/slides/slide%d.xml'):format(i), slide, CONTENT .. '.slide+xml')
        add(('ppt/slides/_rels/slide%d.xml.rels'):format(i), relationships(entries))
        pres_rels[#pres_rels + 1] = { 'slide', ('slides/slide%d.xml'):format(i) }
        slide_ids[i] = ('<p:sldId id="%d" r:id="rId%d"/>'):format(i + 255, #pres_rels)
    end
    add('_rels/.rels', relationships({ { 'officeDocument', 'ppt/presentation.xml' } }))
    add('ppt/_rels/presentation.xml.rels', relationships(pres_rels))
    local presentation = ('<p:presentation %s><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'):format(PREFIXES)
        .. '<p:sldIdLst>' .. table.concat(slide_ids) .. '</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/>'
        .. '<p:notesSz cx="6858000" cy="9144000"/><p:custDataLst><p:custData r:id="rId2"/></p:custDataLst></p:presentation>'
    add('ppt/presentation.xml', presentation, CONTENT .. '.presentation.main+xml')
    add('customXml/item1.xml', ('<baseline xmlns="%s" version="1" encoding="base64" sha256="%s">%s</baseline>'):format(
        package.baseline_ns, baseline.digest, package.base64(baseline.payload)))
    local custom = 'http://schemas.openxmlformats.org/officeDocument/2006/customXml'
    local props = ('<ds:datastoreItem xmlns:ds="%s" ds:itemID="{%s}"><ds:schemaRefs><ds:schemaRef ds:uri="%s"/>'
        .. '</ds:schemaRefs></ds:datastoreItem>'):format(custom, baseline.manifest.instance, package.baseline_ns)
    add('customXml/itemProps1.xml', props, 'application/vnd.openxmlformats-officedocument.customXmlProperties+xml')
    add('customXml/_rels/item1.xml.rels', relationships({ { 'customXmlProps', 'itemProps1.xml' } }))
    add('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        .. '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        .. '<Default Extension="xml" ContentType="application/xml"/>' .. table.concat(types) .. '</Types>')
    return package.zip(parts)
end

return writer
