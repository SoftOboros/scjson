/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
using System;
using System.Linq;
using System.Xml.Linq;
using Newtonsoft.Json.Linq;
using Xunit;

namespace ScjsonCli.Tests;

/// <summary>Exercise documentation and unresolved includes through both public conversions.</summary>
public class DocumentationTests
{
    /// <summary>Check each leading comment on both passes through the public API.</summary>
    [Fact]
    public void PreservesInlineChartDocumentation()
    {
        string xml = """<scxml><state id="s"><invoke><content><!--chart--><scxml><!--inner--><final id="f"/></scxml><!--wrapper--></content></invoke></state></scxml>""";
        for (int pass = 0; pass < 2; pass++)
        {
            xml = Converter.JsonToXml(Converter.XmlToJson(xml, true), true);
            string compact = string.Concat(xml.Where(ch => !char.IsWhiteSpace(ch)));
            Assert.Contains("<!--wrapper--><content", compact);
            Assert.Contains("<!--chart--><scxml", compact);
            Assert.Contains("<!--inner--><final", compact);
            Assert.Equal(3, XDocument.Parse(xml).DescendantNodes().OfType<XComment>().Count());
        }
    }

    /// <summary>Keep comments associated with their own occurrence during grouping.</summary>
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void PreservesDocumentation(bool omit)
    {
        string json = Converter.XmlToJson("""<!--root--><scxml><!-- first --><!--second--><state id="s"><!-- a --><onentry><!-- b --><log/><raise event="next"/><!-- c --><log/></onentry><!-- tail --></state><script><!--ignore-->run()</script></scxml><!--after-->""", omit);
        var root = JObject.Parse(json);
        Assert.Equal(new[] { "root", "after" }, root["help_text"]!.Values<string>());
        Assert.Equal(new[] { "first", "second", "tail" }, root.SelectToken("state[0].help_text")!.Values<string>());
        Assert.Equal("c", (string)root.SelectToken("state[0].onentry[0].log[1].help_text[0]")!);
        Assert.DoesNotContain("ignore", json);
        var xml = Converter.JsonToXml(json, omit);
        Assert.DoesNotContain("help_text", xml);
        Assert.Equal(8, XDocument.Parse(xml).DescendantNodes().OfType<XComment>().Count());
    }

    /// <summary>Validate metadata before pruning and repair unsafe XML comments.</summary>
    [Fact]
    public void ChecksHelp()
    {
        Assert.Throws<InvalidOperationException>(() => Converter.JsonToXml("""{"help_text":"bad"}"""));
        Assert.Throws<InvalidOperationException>(() => Converter.JsonToXml("""{"help_text":[null]}"""));
        var doc = XDocument.Parse(Converter.JsonToXml("""{"help_text":["a--b-"]}"""));
        Assert.Equal("a- -b- ", doc.Nodes().OfType<XComment>().Single().Value);
    }

    /// <summary>Preserve namespaces and fallback without opening external documents.</summary>
    [Fact]
    public void KeepsIncludes()
    {
        string json = Converter.XmlToJson("""<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:i="http://www.w3.org/2001/XInclude"><i:include href="missing.xml"><i:fallback><state id="f"/></i:fallback></i:include><i:include href="second.xml"/></scxml>""");
        Assert.Equal("{http://www.w3.org/2001/XInclude}include", (string)JObject.Parse(json).SelectToken("other_element[0].qname")!);
        var root = XElement.Parse(Converter.JsonToXml(json));
        XNamespace xi = "http://www.w3.org/2001/XInclude";
        Assert.Equal(2, root.Elements(xi + "include").Count());
        Assert.Equal("f", (string)root.Descendants(xi + "fallback").Single().Elements().Single().Attribute("id")!);
    }
}
