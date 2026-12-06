# frozen_string_literal: true

# Part of the scjson project. Licensed under the BSD 1-Clause License.

require 'cgi'
require 'pathname'

module Scjson
  module Pptx
    class Writer
      P = NS.fetch('p')
      A = NS.fetch('a')
      R = NS.fetch('r')
      PREFIXES = %(xmlns:p="#{P}" xmlns:a="#{A}" xmlns:r="#{R}").freeze
      CONTENT = 'application/vnd.openxmlformats-officedocument.presentationml'
      TABLE_URI = 'http://schemas.openxmlformats.org/drawingml/2006/table'
      GROUP = '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>' \
              '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>' \
              '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
      COLOR_MAP = '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" ' \
                  'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" ' \
                  'hlink="hlink" folHlink="folHlink"/>'
      MASTER_MAPPING = '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
      EMU = 9525

      def initialize(sheets, baseline)
        @sheets = sheets
        @baseline = baseline
        @parts = {}
        @types = {}
        @tag_number = 0
      end

      def write
        add_master
        add_slides
        add_presentation
        add_carrier
        content_types
        if @parts.length > 4096 || @parts.values.sum(&:bytesize) > EXPANDED_LIMIT
          raise Error, 'package-parts'
        end

        data = Zip::OutputStream.write_buffer do |zip|
          @parts.each do |part, xml|
            zip.put_next_entry(part)
            zip.write(%(<?xml version="1.0" encoding="UTF-8" standalone="yes"?>) + xml)
          end
        end.string
        raise Error, 'package-size' if data.bytesize > LIMIT

        data
      end

      private

      def escape(text)
        CGI.escapeHTML(text.to_s.gsub(/[^\u0009\u000A\u000D\u0020-\uD7FF\uE000-\uFFFD\u{10000}-\u{10FFFF}]/, ''))
      end

      def emu(number)
        (number * EMU).round
      end

      def part(name, xml, kind = nil)
        @parts[name] = xml
        @types[name] = kind if kind
      end

      def relationships(name, entries)
        body = entries.map do |id, type, target|
          uri = type.start_with?('http') ? type : "#{R}/#{type}"
          %(<Relationship Id="#{id}" Type="#{uri}" Target="#{escape(target)}"/>)
        end.join
        part(name, %(<Relationships xmlns="#{NS['pkg']}">#{body}</Relationships>))
      end

      def transform(prefix, bounds, rotation = 0, flip = false)
        x, y, width, height = bounds.map { |value| emu(value) }
        attrs = rotation.zero? ? '' : %( rot="#{(rotation % 360 * 60_000).round}")
        attrs += ' flipH="1"' if flip
        %(<#{prefix}:xfrm#{attrs}><a:off x="#{x}" y="#{y}"/><a:ext cx="#{width}" cy="#{height}"/></#{prefix}:xfrm>)
      end

      def text(prefix, caption, size, align = 'l')
        %(<#{prefix}:txBody><a:bodyPr wrap="square" anchor="ctr" lIns="24000" rIns="24000" tIns="14000" bIns="14000"/> \
<a:lstStyle/><a:p><a:pPr algn="#{align}"/><a:r><a:rPr lang="en-US" sz="#{size}"/><a:t>#{escape(caption)}</a:t></a:r></a:p></#{prefix}:txBody>)
      end

      def native(mark, id, tag, link)
        key = escape(mark[:key] || mark[:role])
        href = link ? %(<a:hlinkClick r:id="#{link}" action="ppaction://hlinksldjump"/>) : ''
        tag_ref = tag ? %(<p:custDataLst><p:tags r:id="#{tag}"/></p:custDataLst>) : ''
        properties = %(<p:cNvPr id="#{id}" name="#{key}">#{href}</p:cNvPr>)
        nv_pr = "<p:nvPr>#{tag_ref}</p:nvPr>"
        if mark[:table]
          table(mark, "#{properties}<p:cNvGraphicFramePr/>#{nv_pr}")
        elsif mark[:path]
          route(mark, "#{properties}<p:cNvSpPr/>#{nv_pr}")
        else
          shape(mark, "#{properties}<p:cNvSpPr/>#{nv_pr}")
        end
      end

      def brush(fill)
        return '<a:noFill/><a:ln><a:noFill/></a:ln>' unless fill

        %(<a:solidFill><a:srgbClr val="#{fill}"/></a:solidFill><a:ln w="12700"><a:solidFill><a:srgbClr val="486980"/></a:solidFill></a:ln>)
      end

      def shape(mark, properties)
        role = mark.fetch(:role)
        shape = { 'STATE' => 'roundRect', 'INPUT' => 'homePlate', 'OUTPUT' => 'homePlate' }.fetch(role, 'rect')
        xfrm = transform('a', surface(mark), mark.fetch(:rotation, 0))
        caption = if role == 'FRAME'
                    ''
                  else
                    text('p', mark[:caption], role == 'TITLE' ? 2000 : 1200, role == 'STATE' ? 'ctr' : 'l')
                  end
        %(<p:sp><p:nvSpPr>#{properties}</p:nvSpPr><p:spPr>#{xfrm}<a:prstGeom prst="#{shape}"><a:avLst/></a:prstGeom>#{brush(mark[:fill])}</p:spPr>#{caption}</p:sp>)
      end

      def table(mark, properties)
        widths, heights, rows = mark.fetch(:table)
        columns = widths.map { |width| %(<a:gridCol w="#{emu(width)}"/>) }.join
        cells = rows.each_with_index.map do |row, index|
          bg = index.zero? ? 'D9EAF5' : (index.even? ? 'FFFFFF' : 'F0F6FA')
          contents = row.map do |caption|
            %(<a:tc>#{text('a', caption, 1050)}<a:tcPr><a:solidFill><a:srgbClr val="#{bg}"/></a:solidFill></a:tcPr></a:tc>)
          end.join
          %(<a:tr h="#{emu(heights.fetch(index))}">#{contents}</a:tr>)
        end.join
        xfrm = transform('p', surface(mark))
        %(<p:graphicFrame><p:nvGraphicFramePr>#{properties}</p:nvGraphicFramePr>#{xfrm}<a:graphic> \
<a:graphicData uri="#{TABLE_URI}"><a:tbl><a:tblPr/><a:tblGrid>#{columns}</a:tblGrid>#{cells}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>)
      end

      def route(mark, properties)
        x, y, width, height = mark.fetch(:bounds)
        commands = mark.fetch(:path).map do |kind, vertices|
          points = vertices.map { |u, v| %(<a:pt x="#{emu(u - x)}" y="#{emu(v - y)}"/>) }.join
          "<a:#{kind}>#{points}</a:#{kind}>"
        end.join
        xfrm = transform('a', surface(mark))
        %(<p:sp><p:nvSpPr>#{properties}</p:nvSpPr><p:spPr>#{xfrm}<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/> \
<a:cxnLst/><a:rect l="l" t="t" r="r" b="b"/><a:pathLst><a:path w="#{emu(width)}" h="#{emu(height)}" fill="none">#{commands}</a:path></a:pathLst> \
</a:custGeom><a:noFill/><a:ln w="15875"><a:solidFill><a:srgbClr val="486980"/></a:solidFill><a:tailEnd type="triangle"/></a:ln></p:spPr></p:sp>)
      end

      def surface(mark)
        x, y, w, h = mark.fetch(:bounds)
        [x + 50, y + 80, w, h]
      end

      def tag_part(key)
        @tag_number += 1
        name = "tag#{@tag_number}.xml"
        body = @baseline.tags(key).map { |tag, value| %(<p:tag name="#{tag}" val="#{escape(value)}"/>) }.join
        part("ppt/tags/#{name}", %(<p:tagLst xmlns:p="#{P}">#{body}</p:tagLst>), "#{CONTENT}.tags+xml")
        "../tags/#{name}"
      end

      def add_slides
        positions = @sheets.each_with_index.to_h { |sheet, i| [sheet[:id], i + 1] }
        @sheets.each_with_index do |sheet, index|
          entries = [['rId1', 'slideLayout', '../slideLayouts/slideLayout1.xml']]
          shapes = sheet.fetch(:marks).each_with_index.map do |mark, i|
            tag = nil
            if mark[:key]
              tag = "rId#{entries.length + 1}"
              entries << [tag, 'tags', tag_part(mark[:key])]
            end
            link = nil
            if mark[:destination]
              link = "rId#{entries.length + 1}"
              entries << [link, 'slide', "slide#{positions.fetch(mark[:destination])}.xml"]
            end
            native(mark, i + 2, tag, link)
          end.join
          body = %(<p:sld #{PREFIXES}><p:cSld name="#{escape(sheet[:title])}"><p:spTree>#{GROUP}#{shapes}</p:spTree></p:cSld>#{MASTER_MAPPING}</p:sld>)
          part("ppt/slides/slide#{index + 1}.xml", body, "#{CONTENT}.slide+xml")
          relationships("ppt/slides/_rels/slide#{index + 1}.xml.rels", entries)
        end
      end

      def add_presentation
        relationships('_rels/.rels', [['rId1', 'officeDocument', 'ppt/presentation.xml']])
        entries = [['rId1', 'slideMaster', 'slideMasters/slideMaster1.xml'],
                   ['rId2', 'customXml', '../customXml/item1.xml']]
        ids = @sheets.each_with_index.map do |_, i|
          rid = "rId#{i + 3}"
          entries << [rid, 'slide', "slides/slide#{i + 1}.xml"]
          %(<p:sldId id="#{i + 256}" r:id="#{rid}"/>)
        end.join
        presentation = %(<p:presentation #{PREFIXES}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst> \
<p:sldIdLst>#{ids}</p:sldIdLst><p:sldSz cx="#{emu(1280)}" cy="#{emu(720)}"/><p:notesSz cx="6858000" cy="9144000"/> \
<p:custDataLst><p:custData r:id="rId2"/></p:custDataLst></p:presentation>)
        part('ppt/presentation.xml', presentation, "#{CONTENT}.presentation.main+xml")
        relationships('ppt/_rels/presentation.xml.rels', entries)
      end

      def add_carrier
        item = %(<baseline xmlns="#{NS['sc']}" version="1" encoding="base64" sha256="#{@baseline.digest}">#{Base64.strict_encode64(@baseline.payload)}</baseline>)
        part('customXml/item1.xml', item)
        namespace = 'http://schemas.openxmlformats.org/officeDocument/2006/customXml'
        properties = %(<ds:datastoreItem ds:itemID="{#{@baseline.manifest['instance']}}" xmlns:ds="#{namespace}"> \
<ds:schemaRefs><ds:schemaRef ds:uri="#{NS['sc']}"/></ds:schemaRefs></ds:datastoreItem>)
        part('customXml/itemProps1.xml', properties, 'application/vnd.openxmlformats-officedocument.customXmlProperties+xml')
        relationships('customXml/_rels/item1.xml.rels', [['rId1', 'customXmlProps', 'itemProps1.xml']])
      end

      def add_master
        tree = "<p:spTree>#{GROUP}</p:spTree>"
        master = %(<p:sldMaster #{PREFIXES}><p:cSld name="scjson">#{tree}</p:cSld>#{COLOR_MAP} \
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst> \
<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>)
        part('ppt/slideMasters/slideMaster1.xml', master, "#{CONTENT}.slideMaster+xml")
        relationships('ppt/slideMasters/_rels/slideMaster1.xml.rels',
                      [['rId1', 'slideLayout', '../slideLayouts/slideLayout1.xml'], ['rId2', 'theme', '../theme/theme1.xml']])
        layout = %(<p:sldLayout #{PREFIXES} type="blank" preserve="1"><p:cSld name="Blank">#{tree}</p:cSld>#{MASTER_MAPPING}</p:sldLayout>)
        part('ppt/slideLayouts/slideLayout1.xml', layout, "#{CONTENT}.slideLayout+xml")
        relationships('ppt/slideLayouts/_rels/slideLayout1.xml.rels', [['rId1', 'slideMaster', '../slideMasters/slideMaster1.xml']])
        part('ppt/theme/theme1.xml', theme, 'application/vnd.openxmlformats-officedocument.drawingml.theme+xml')
      end

      def theme
        colors = %w[dk1 lt1 dk2 lt2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink]
        palette = %w[000000 FFFFFF 243753 EFF4FE 486980 518B78 C17648 8A6A8A 497A9C BB9447 0563C1 954F72]
        scheme = colors.zip(palette).map { |role, color| %(<a:#{role}><a:srgbClr val="#{color}"/></a:#{role}>) }.join
        faces = %w[majorFont minorFont].map do |slot|
          %(<a:#{slot}><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:#{slot}>)
        end.join
        fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        lines = [6350, 12_700, 19_050].map { |width| %(<a:ln w="#{width}">#{fill}<a:prstDash val="solid"/></a:ln>) }.join
        effects = '<a:effectStyle><a:effectLst/></a:effectStyle>' * 3
        %(<a:theme xmlns:a="#{A}" name="scjson"><a:themeElements><a:clrScheme name="scjson">#{scheme}</a:clrScheme> \
<a:fontScheme name="scjson">#{faces}</a:fontScheme><a:fmtScheme name="scjson"><a:fillStyleLst>#{fill * 3}</a:fillStyleLst> \
<a:lnStyleLst>#{lines}</a:lnStyleLst><a:effectStyleLst>#{effects}</a:effectStyleLst><a:bgFillStyleLst>#{fill * 3}</a:bgFillStyleLst> \
</a:fmtScheme></a:themeElements></a:theme>)
      end

      def content_types
        overrides = @types.map { |name, type| %(<Override PartName="/#{name}" ContentType="#{type}"/>) }.join
        defaults = '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' \
                   '<Default Extension="xml" ContentType="application/xml"/>'
        part('[Content_Types].xml', %(<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">#{defaults}#{overrides}</Types>))
      end
    end
  end
end
