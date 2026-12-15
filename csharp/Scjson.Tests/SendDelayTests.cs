/*
Agent Name: cs-send-delay-tests
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/

#nullable enable

using System.Linq;
using System.Xml.Linq;
using Newtonsoft.Json.Linq;
using Xunit;

namespace ScjsonCli.Tests;

/// <summary>Verify send delay presence independently of runtime defaults.</summary>
public class SendDelayTests
{
    private static JObject ConvertChart(string body, bool omit = true)
    {
        string xml = "<scxml xmlns='http://www.w3.org/2005/07/scxml' version='1.0'>"
            + "<state id='s'>" + body + "</state></scxml>";
        return JObject.Parse(Converter.XmlToJson(xml, omit));
    }

    [Fact]
    public void OmitsOnlyTheDefaultProcessorAlias()
    {
        var chart = ConvertChart("<onentry><send type='scxml'/><send typeexpr='p'/><send type='x-host'/>"
            + "<assign location='v' type='replacechildren'/></onentry>"
            + "<invoke type='scxml'/><invoke typeexpr='q'/><invoke type='urn:processor'/>");
        var doc = XDocument.Parse(Converter.JsonToXml(chart.ToString()));
        XNamespace ns = "http://www.w3.org/2005/07/scxml";
        foreach (var kind in new[] { "send", "invoke" })
        {
            var actions = doc.Descendants(ns + kind).ToArray();
            Assert.Equal(3, actions.Length);
            Assert.Null(actions[0].Attribute("type"));
            Assert.Null(actions[1].Attribute("type"));
            Assert.Equal(kind == "send" ? "p" : "q", (string?)actions[1].Attribute("typeexpr"));
            Assert.Equal(kind == "send" ? "x-host" : "urn:processor", (string?)actions[2].Attribute("type"));
        }
        Assert.Equal("replacechildren", (string?)doc.Descendants(ns + "assign").Single().Attribute("type"));
    }

    private static JObject Send(JObject chart) =>
        Assert.IsType<JObject>(Assert.Single(chart.SelectTokens("$..send[*]")));

    private static XElement Exported(JObject chart) =>
        Assert.Single(XDocument.Parse(Converter.JsonToXml(chart.ToString()))
            .Descendants().Where(node => node.Name.LocalName == "send"));

    [Theory]
    [InlineData("<onentry>{0}</onentry>")]
    [InlineData("<onexit>{0}</onexit>")]
    [InlineData("<transition event='go'>{0}</transition>")]
    [InlineData("<onentry><if cond='true'>{0}</if></onentry>")]
    [InlineData("<onentry><foreach array='items' item='i'>{0}</foreach></onentry>")]
    public void AbsentAcrossPositions(string wrapper)
    {
        var chart = ConvertChart(string.Format(wrapper, "<send event='e'/>"));
        Assert.Equal("e", (string?)Send(chart)["event"]);
        Assert.False(Send(chart).ContainsKey("delay"));
        Assert.Null(Exported(chart).Attribute("delay"));
    }

    [Theory]
    [InlineData("eventexpr", "name")]
    [InlineData("target", "#_internal")]
    [InlineData("target", "_internal")]
    [InlineData("delayexpr", "timer")]
    public void AttributesDoNotImplyDelay(string key, string value)
    {
        foreach (bool omit in new[] { true, false })
        {
            string eventAttr = key == "eventexpr" ? "" : "event='e' ";
            var chart = ConvertChart($"<onentry><send {eventAttr}{key}='{value}'/></onentry>", omit);
            Assert.Equal(value, (string?)Send(chart)[key]);
            if (omit) Assert.False(Send(chart).ContainsKey("delay"));
            Assert.Null((string?)Send(chart)["delay"]);
            var xml = Exported(chart);
            Assert.Equal(value, (string?)xml.Attribute(key));
            Assert.Null(xml.Attribute("delay"));
        }
    }

    [Theory]
    [InlineData("0s")]
    [InlineData("2s")]
    [InlineData("500ms")]
    [InlineData("")]
    [InlineData("  ")]
    public void AuthoredStringIsExact(string value)
    {
        var chart = ConvertChart($"<onentry><send event='e' delay='{value}'/></onentry>");
        Assert.Equal(value, (string?)Send(chart)["delay"]);
        Assert.Equal(value, (string?)Exported(chart).Attribute("delay"));
    }

    [Fact]
    public void NullExportsAsAbsent()
    {
        var chart = ConvertChart("<onentry><send event='e'/></onentry>");
        Send(chart)["delay"] = JValue.CreateNull();
        Assert.Null(Exported(chart).Attribute("delay"));
    }
}
