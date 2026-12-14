/*
Agent Name: converter-order
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
#nullable enable
using System;
using System.Linq;
using System.Xml.Linq;
using Newtonsoft.Json.Linq;
using Xunit;

namespace ScjsonCli.Tests;

/// <summary>Verify owner-local ordering in the public conversion APIs.</summary>
public class ChildOrderTests
{
    /// <summary>Preserve empty children and multiple branches with and without pruning.</summary>
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void RestoresMixedSequences(bool omit)
    {
        const string source = "<scxml><parallel><parallel id='p'/><state id='s'/></parallel><final/><state><onentry><if cond='a'><raise event='a'/><elseif cond='b'/><log/><elseif cond='c'/><else/><raise event='z'/></if></onentry></state></scxml>";
        string json = Converter.XmlToJson(source, omit);
        var root = JObject.Parse(json);
        Assert.Equal("parallel,final,state", string.Join(",", root["state_order"]!.Values<string>()));
        Assert.Equal("parallel,state", string.Join(",", root.SelectToken("parallel[0].region_order")!.Values<string>()));
        var branch = root.SelectToken("state[0].onentry[0].if_value[0]")!;
        Assert.Equal(2, branch["elseif"]!.Count());
        Assert.Equal("raise,elseif,log,elseif,else,raise", string.Join(",", branch["execution_order"]!.Values<string>()));
        string xml = Converter.JsonToXml(json, omit);
        Assert.DoesNotContain("_order", xml);
        Assert.Equal(XDocument.Parse(source).Descendants().Select(n => n.Name.LocalName),
                     XDocument.Parse(xml).Descendants().Select(n => n.Name.LocalName));
    }

    /// <summary>Structural fallback and explicit order are independent of key order.</summary>
    [Fact]
    public void RestoresStructuralOrder()
    {
        const string groups = "\"final\":[{}],\"state\":[{\"id\":\"s\"}]";
        string legacy = Converter.JsonToXml("{" + groups + "}");
        Assert.Equal("state", XElement.Parse(legacy).Elements().First().Name.LocalName);
        string xml = Converter.JsonToXml("{" + groups + ",\"state_order\":[\"final\",\"state\"]}");
        Assert.Equal("final", XElement.Parse(xml).Elements().First().Name.LocalName);
        Assert.DoesNotContain("_order", Converter.JsonToXml("{\"state_order\":[]}"));
    }

    /// <summary>Reject invalid explicit fields before cleanup can hide them.</summary>
    [Theory]
    [InlineData("{\"state_order\":null}")]
    [InlineData("{\"state_order\":\"\"}")]
    [InlineData("{\"state_order\":[null]}")]
    [InlineData("{\"region_order\":[]}")]
    [InlineData("{\"state_order\":[\"other\"]}")]
    [InlineData("{\"state_order\":[],\"state\":[{}]}")]
    [InlineData("{\"state_order\":[\"final\",\"final\"],\"final\":[{}]}")]
    [InlineData("{\"parallel\":[{\"region_order\":[\"final\"],\"final\":[{}]}]}")]
    [InlineData("{\"onentry\":[{\"execution_order\":[\"else\"],\"else_value\":{}}]}")]
    [InlineData("{\"if_value\":[{\"execution_order\":[\"else\",\"elseif\"],\"else_value\":{},\"elseif\":{}}]}")]
    [InlineData("{\"if_value\":[{\"else_value\":[{},{}]}]}")]
    public void RejectsMalformedOrder(string bad)
    {
        Assert.Throws<InvalidOperationException>(() => Converter.JsonToXml(bad));
    }
}
