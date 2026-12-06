package pptx

import (
	"archive/zip"
	"bytes"
	"encoding/json"
	"encoding/xml"
	"fmt"
	"math"
	"slices"
	"strings"
)

const emuPerPixel = 9525.0
const presentationType = "application/vnd.openxmlformats-officedocument.presentationml"
const drawingType = "application/vnd.openxmlformats-officedocument.drawingml"
const tableURI = "http://schemas.openxmlformats.org/drawingml/2006/table"
const contentTypeNS = "http://schemas.openxmlformats.org/package/2006/content-types"

const rootShapeGroup = `<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>`

func escape(s string) string {
	var out strings.Builder
	_ = xml.EscapeText(&out, []byte(s))
	return out.String()
}
func emu(px float64) int64 { return int64(math.Round(px * emuPerPixel)) }

type fit struct{ scale, x, y float64 }

func fitPage(s *sheet) fit {
	x, y, right, bottom := 0.0, 0.0, frameSize[0], frameSize[1]
	for _, mark := range s.marks {
		b := mark.bounds
		x, y = min(x, b[0]), min(y, b[1])
		right, bottom = max(right, b[0]+b[2]), max(bottom, b[1]+b[3])
	}
	scale := min(1, frameSize[0]/(right-x), frameSize[1]/(bottom-y))
	return fit{scale, 56 - scale*x, 72 - scale*y}
}
func (f fit) surface(b box) [4]int64 {
	return [4]int64{emu(f.x + b[0]*f.scale), emu(f.y + b[1]*f.scale), emu(b[2] * f.scale), emu(b[3] * f.scale)}
}
func xfrm(prefix string, s [4]int64, rotation float64) string {
	var attr string
	native := math.Mod(rotation, 360)
	if native < 0 {
		native += 360
	}
	if angle := int64(math.Round(native * 60000)); angle != 0 {
		attr = fmt.Sprintf(` rot="%d"`, angle)
	}
	return fmt.Sprintf(`<%s:xfrm%s><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></%s:xfrm>`, prefix, attr, s[0], s[1], s[2], s[3], prefix)
}
func textBody(prefix, text string, size int, align string) string {
	return fmt.Sprintf(`<%s:txBody><a:bodyPr wrap="square" anchor="ctr" lIns="24000" rIns="24000" tIns="14000" bIns="14000"/><a:lstStyle/><a:p><a:pPr algn="%s"/><a:r><a:rPr lang="en-US" sz="%d"/><a:t>%s</a:t></a:r></a:p></%s:txBody>`, prefix, align, size, escape(text), prefix)
}
func shapePrelude(id int, key, tag, link, inner string) string {
	var out strings.Builder
	fmt.Fprintf(&out, `<p:cNvPr id="%d" name="%s">`, id, escape(key))
	if link != "" {
		fmt.Fprintf(&out, `<a:hlinkClick r:id="%s" action="ppaction://hlinksldjump"/>`, link)
	}
	out.WriteString("</p:cNvPr>" + inner + "<p:nvPr>")
	if tag != "" {
		fmt.Fprintf(&out, `<p:custDataLst><p:tags r:id="%s"/></p:custDataLst>`, tag)
	}
	out.WriteString("</p:nvPr>")
	return out.String()
}
func writeMark(m mark, f fit, id int, tag, link string) string {
	b := f.surface(m.bounds)
	if m.grid != nil {
		return writeGrid(m, b, f.scale, id, tag)
	}
	prelude := shapePrelude(id, m.key, tag, link, "<p:cNvSpPr/>")
	var out strings.Builder
	fmt.Fprintf(&out, `<p:sp><p:nvSpPr>%s</p:nvSpPr><p:spPr>%s`, prelude, xfrm("a", b, m.rotation))
	if len(m.route) > 0 {
		writeRoute(&out, m)
		out.WriteString("</p:spPr></p:sp>")
		return out.String()
	}
	geometry := "rect"
	if m.role == "STATE" {
		geometry = "roundRect"
	}
	if m.role == "INPUT" || m.role == "OUTPUT" {
		geometry = "homePlate"
	}
	fmt.Fprintf(&out, `<a:prstGeom prst="%s"><a:avLst/></a:prstGeom>`, geometry)
	if m.fill != "" {
		fmt.Fprintf(&out, `<a:solidFill><a:srgbClr val="%s"/></a:solidFill><a:ln w="12700"><a:solidFill><a:srgbClr val="486980"/></a:solidFill></a:ln>`, m.fill)
	} else {
		out.WriteString("<a:noFill/><a:ln><a:noFill/></a:ln>")
	}
	out.WriteString("</p:spPr>")
	if m.role != "FRAME" {
		size, align := 1200, "l"
		if m.role == "TITLE" {
			size = 2000
		}
		if m.role == "STATE" {
			align = "ctr"
		}
		out.WriteString(textBody("p", m.caption, size, align))
	}
	out.WriteString("</p:sp>")
	return out.String()
}
func writeRoute(out *strings.Builder, m mark) {
	fmt.Fprintf(out, `<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="l" t="t" r="r" b="b"/><a:pathLst><a:path w="%d" h="%d" fill="none">`, emu(m.bounds[2]), emu(m.bounds[3]))
	for _, cmd := range m.route {
		fmt.Fprintf(out, "<a:%s>", cmd.name)
		for _, pt := range cmd.points {
			fmt.Fprintf(out, `<a:pt x="%d" y="%d"/>`, emu(pt[0]-m.bounds[0]), emu(pt[1]-m.bounds[1]))
		}
		fmt.Fprintf(out, "</a:%s>", cmd.name)
	}
	out.WriteString(`</a:path></a:pathLst></a:custGeom><a:noFill/><a:ln w="15875"><a:solidFill><a:srgbClr val="486980"/></a:solidFill><a:tailEnd type="triangle"/></a:ln>`)
}
func writeGrid(m mark, b [4]int64, scale float64, id int, tag string) string {
	prelude := shapePrelude(id, m.key, tag, "", "<p:cNvGraphicFramePr/>")
	var out strings.Builder
	fmt.Fprintf(&out, `<p:graphicFrame><p:nvGraphicFramePr>%s</p:nvGraphicFramePr>%s<a:graphic><a:graphicData uri="%s"><a:tbl><a:tblPr/><a:tblGrid>`, prelude, xfrm("p", b, 0), tableURI)
	for _, w := range m.grid.widths {
		fmt.Fprintf(&out, `<a:gridCol w="%d"/>`, emu(w*scale))
	}
	out.WriteString("</a:tblGrid>")
	for idx, row := range m.grid.rows {
		fmt.Fprintf(&out, `<a:tr h="%d">`, emu(m.grid.heights[idx]*scale))
		color := "F0F6FA"
		if idx == 0 {
			color = "D9EAF5"
		} else if idx%2 == 0 {
			color = "FFFFFF"
		}
		for _, cell := range row {
			fmt.Fprintf(&out, `<a:tc>%s<a:tcPr><a:solidFill><a:srgbClr val="%s"/></a:solidFill></a:tcPr></a:tc>`, textBody("a", cell, 1050, "l"), color)
		}
		out.WriteString("</a:tr>")
	}
	out.WriteString("</a:tbl></a:graphicData></a:graphic></p:graphicFrame>")
	return out.String()
}

type opcPart struct{ data, contentType string }
type opc map[string]opcPart
type link struct{ kind, target string }

func rid(index int) string { return fmt.Sprintf("rId%d", index+1) }
func (parts opc) addRels(owner string, links ...link) {
	var out strings.Builder
	fmt.Fprintf(&out, `<Relationships xmlns="%s">`, pkg)
	for idx, link := range links {
		fmt.Fprintf(&out, `<Relationship Id="%s" Type="%s/%s" Target="%s"/>`, rid(idx), r, link.kind, escape(link.target))
	}
	out.WriteString("</Relationships>")
	parts[relationPart(owner)] = opcPart{data: out.String()}
}
func (parts opc) packageBytes() ([]byte, error) {
	if len(parts)+1 > maxEntries {
		return nil, bad("package-parts", "too many rendered parts")
	}
	var types strings.Builder
	fmt.Fprintf(&types, `<Types xmlns="%s"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>`, contentTypeNS)
	var uncompressed int
	for _, name := range keys(parts) {
		part := parts[name]
		uncompressed += len(part.data)
		if uncompressed > MaxExpanded {
			return nil, bad("package-parts", "render exceeds portable package limits")
		}
		if part.contentType != "" {
			fmt.Fprintf(&types, `<Override PartName="/%s" ContentType="%s"/>`, name, part.contentType)
		}
	}
	types.WriteString("</Types>")
	parts["[Content_Types].xml"] = opcPart{data: types.String()}
	var out bytes.Buffer
	writer := zip.NewWriter(&out)
	for _, name := range keys(parts) {
		part, err := writer.Create(name)
		if err != nil {
			return nil, err
		}
		if _, err = part.Write([]byte(parts[name].data)); err != nil {
			return nil, err
		}
	}
	if err := writer.Close(); err != nil {
		return nil, err
	}
	if out.Len() > MaxFile {
		return nil, bad("package-size", "")
	}
	return out.Bytes(), nil
}
func theme() string {
	var out strings.Builder
	fmt.Fprintf(&out, `<a:theme name="scjson" xmlns:a="%s"><a:themeElements><a:clrScheme name="scjson">`, a)
	for _, item := range [][2]string{{"dk1", "000000"}, {"lt1", "FFFFFF"}, {"dk2", "243753"}, {"lt2", "EFF4FE"}, {"accent1", "486980"}, {"accent2", "518B78"}, {"accent3", "C17648"}, {"accent4", "8A6A8A"}, {"accent5", "497A9C"}, {"accent6", "BB9447"}, {"hlink", "0563C1"}, {"folHlink", "954F72"}} {
		fmt.Fprintf(&out, `<a:%s><a:srgbClr val="%s"/></a:%s>`, item[0], item[1], item[0])
	}
	out.WriteString(`</a:clrScheme><a:fontScheme name="scjson"><a:majorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme><a:fmtScheme name="scjson"><a:fillStyleLst>`)
	brush := `<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>`
	out.WriteString(strings.Repeat(brush, 3) + "</a:fillStyleLst><a:lnStyleLst>")
	for _, w := range []int{6350, 12700, 19050} {
		fmt.Fprintf(&out, `<a:ln w="%d">%s<a:prstDash val="solid"/></a:ln>`, w, brush)
	}
	out.WriteString("</a:lnStyleLst><a:effectStyleLst>")
	out.WriteString(strings.Repeat("<a:effectStyle><a:effectLst/></a:effectStyle>", 3))
	out.WriteString("</a:effectStyleLst><a:bgFillStyleLst>")
	out.WriteString(strings.Repeat(brush, 3) + "</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>")
	return out.String()
}
func baseParts() opc {
	parts := opc{}
	parts.addRels("", link{"officeDocument", "ppt/presentation.xml"})
	master := "ppt/slideMasters/slideMaster1.xml"
	layout := "ppt/slideLayouts/slideLayout1.xml"
	parts[master] = opcPart{fmt.Sprintf(`<p:sldMaster xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"><p:cSld name="scjson"><p:spTree>%s</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>`, p, a, r, rootShapeGroup), presentationType + ".slideMaster+xml"}
	parts.addRels(master, link{"slideLayout", "../slideLayouts/slideLayout1.xml"}, link{"theme", "../theme/theme1.xml"})
	parts[layout] = opcPart{fmt.Sprintf(`<p:sldLayout xmlns:p="%s" xmlns:a="%s" xmlns:r="%s" type="blank" preserve="1"><p:cSld name="Blank"><p:spTree>%s</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>`, p, a, r, rootShapeGroup), presentationType + ".slideLayout+xml"}
	parts.addRels(layout, link{"slideMaster", "../slideMasters/slideMaster1.xml"})
	parts["ppt/theme/theme1.xml"] = opcPart{theme(), drawingType + ".theme+xml"}
	return parts
}
func tagsXML(tags map[string]string) string {
	var out strings.Builder
	fmt.Fprintf(&out, `<p:tagLst xmlns:p="%s">`, p)
	for _, name := range keys(tags) {
		fmt.Fprintf(&out, `<p:tag name="%s" val="%s"/>`, escape(name), escape(tags[name]))
	}
	out.WriteString("</p:tagLst>")
	return out.String()
}
func stackOrder(m mark) int {
	switch m.role {
	case "FRAME":
		return 0
	case "ROUTE":
		return 1
	case "STATE":
		return 2
	default:
		return 3
	}
}
func renderPackage(b *baseline, pages []*sheet) ([]byte, error) {
	parts := baseParts()
	slides := map[*sheet]int{}
	for idx, page := range pages {
		slides[page] = idx + 1
	}
	var presentation strings.Builder
	fmt.Fprintf(&presentation, `<p:presentation xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>`, p, a, r)
	presentationLinks := []link{{"slideMaster", "slideMasters/slideMaster1.xml"}, {"customXml", "../customXml/item1.xml"}}
	tagIndex := 1
	for idx, page := range pages {
		pageFile := fmt.Sprintf("slide%d.xml", idx+1)
		owner := "ppt/slides/" + pageFile
		fmt.Fprintf(&presentation, `<p:sldId id="%d" r:id="%s"/>`, idx+256, rid(len(presentationLinks)))
		presentationLinks = append(presentationLinks, link{"slide", "slides/" + pageFile})
		var slide strings.Builder
		fmt.Fprintf(&slide, `<p:sld xmlns:p="%s" xmlns:a="%s" xmlns:r="%s"><p:cSld name="%s"><p:spTree>%s`, p, a, r, escape(page.id), rootShapeGroup)
		slide.WriteString(writeMark(mark{key: "Title", role: "TITLE", caption: page.title, bounds: box{55, 12, 1170, 45}}, fit{scale: 1}, 2, "", ""))
		links := []link{{"slideLayout", "../slideLayouts/slideLayout1.xml"}}
		marks := slices.Clone(page.marks)
		slices.SortStableFunc(marks, func(a, b mark) int { return stackOrder(a) - stackOrder(b) })
		f := fitPage(page)
		for ordinal, m := range marks {
			tagID := rid(len(links))
			tagFile := fmt.Sprintf("tag%d.xml", tagIndex)
			tagIndex++
			links = append(links, link{"tags", "../tags/" + tagFile})
			parts["ppt/tags/"+tagFile] = opcPart{tagsXML(b.tags(m.key)), presentationType + ".tags+xml"}
			linkID := ""
			if m.target != nil {
				number := slides[m.target]
				if number == 0 {
					return nil, bad("invalid-link-destination", m.key)
				}
				linkID = rid(len(links))
				links = append(links, link{"slide", fmt.Sprintf("slide%d.xml", number)})
			}
			slide.WriteString(writeMark(m, f, ordinal+3, tagID, linkID))
		}
		slide.WriteString("</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>")
		parts[owner] = opcPart{slide.String(), presentationType + ".slide+xml"}
		parts.addRels(owner, links...)
	}
	fmt.Fprintf(&presentation, `</p:sldIdLst><p:sldSz cx="%d" cy="%d"/><p:notesSz cx="6858000" cy="9144000"/><p:custDataLst><p:custData r:id="rId2"/></p:custDataLst></p:presentation>`, emu(1280), emu(720))
	owner := "ppt/presentation.xml"
	parts[owner] = opcPart{presentation.String(), presentationType + ".presentation.main+xml"}
	parts.addRels(owner, presentationLinks...)
	propsID, err := uuid()
	if err != nil {
		return nil, err
	}
	parts["customXml/item1.xml"] = opcPart{data: fmt.Sprintf(`<baseline xmlns="%s" version="1" encoding="base64" sha256="%s">%s</baseline>`, ns, b.digest, encode(b.data))}
	parts["customXml/itemProps1.xml"] = opcPart{fmt.Sprintf(`<ds:datastoreItem xmlns:ds="%s" ds:itemID="{%s}"><ds:schemaRefs/></ds:datastoreItem>`, ds, propsID), "application/vnd.openxmlformats-officedocument.customXmlProperties+xml"}
	parts.addRels("customXml/item1.xml", link{"customXmlProps", "itemProps1.xml"})
	return parts.packageBytes()
}

// Export produces an editable presentation and its matching portable baseline.
func Export(source []byte, view string) (deck, baselineBytes []byte, diagnostics []string, err error) {
	views := map[string][]string{"tabular": {"TABULAR"}, "bubble": {"BUBBLE"}, "both": {"TABULAR", "BUBBLE"}}[view]
	if views == nil {
		return nil, nil, nil, bad("unsupported-view", view)
	}
	root, err := jsonObject(source)
	if err != nil {
		return nil, nil, nil, err
	}
	d := plan{title: str(root["name"]), pairs: map[string][]string{}}
	if d.title == "" {
		d.title = "Statechart"
	}
	if _, err = d.index(root, nil); err != nil {
		return nil, nil, nil, err
	}
	if view != "tabular" {
		if err = d.bubbles(); err != nil {
			return nil, nil, nil, err
		}
	}
	if view != "bubble" {
		d.tables(root)
	}
	var pages []*sheet
	for _, viewName := range views {
		for _, page := range d.pages {
			if page.view == viewName {
				pages = append(pages, page)
			}
		}
	}
	instance, err := uuid()
	if err != nil {
		return nil, nil, nil, err
	}
	observations := object{}
	m := manifest{Version: 1, Instance: instance, Scope: "complete", Views: views, Roots: []string{chartID},
		Charts: []chartRecord{{chartID, "base64", encode(source), digest(source)}}, Objects: map[string]descriptor{},
		Positions: object{"observations": observations}, Pairs: d.pairs}
	for _, page := range pages {
		for _, shape := range page.marks {
			if _, exists := m.Objects[shape.key]; exists {
				return nil, nil, nil, bad("duplicate-object", shape.key)
			}
			m.Objects[shape.key] = descriptor{chartID, page.view, page.id, shape.role, shape.host, shape.pair}
			observations[shape.key] = shape.observed
		}
	}
	raw, err := json.Marshal(m)
	if err != nil {
		return nil, nil, nil, err
	}
	b, err := parseBaseline(raw)
	if err != nil {
		return nil, nil, nil, err
	}
	deck, err = renderPackage(b, pages)
	return deck, raw, d.diagnostics, err
}
