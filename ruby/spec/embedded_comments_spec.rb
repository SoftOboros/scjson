# frozen_string_literal: true

# Agent Name: ruby-embedded-comments
# Part of the scjson project.
# Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
#
# Exercise CONV-F comment ownership across mixed content boundaries.

require_relative 'spec_helper'

RSpec.describe 'embedded chart comments' do
  before { expect(NOKOGIRI_AVAILABLE).to be(true) }

  it 'keeps wrapper, nested root and final documentation separate through both conversions' do
    source = <<~XML
      <scxml xmlns="#{Scjson::XMLNS}" version="1.0"><state id="s"><invoke><content>
        <!--first--><!--second--><scxml version="1.0">
          <!--inside--><final id="f"/><!--trailing-->
        </scxml><!--wrapper-->
      </content></invoke></state></scxml>
    XML
    [true, false].each do |omit|
      wire = JSON.parse(Scjson.xml_to_json(source, omit))
      wrapper = wire.dig('state', 0, 'invoke', 0, 'content', 0)
      nested = wrapper.dig('content', 0)
      expect(wrapper.fetch('help_text')).to eq(['wrapper'])
      expect(nested.fetch('help_text')).to eq(%w[first second trailing])
      expect(nested.dig('final', 0, 'help_text')).to eq(['inside'])

      xml = Scjson.json_to_xml(wire.to_json)
      doc = Nokogiri::XML(xml) { |cfg| cfg.strict.nonet }
      owners = doc.xpath('//comment()').map do |comment|
        [comment.text, comment.xpath('following-sibling::*[1]').first.name]
      end
      expect(owners).to eq([%w[wrapper content], %w[first scxml], %w[second scxml],
                            %w[trailing scxml], %w[inside final]])
      expect(JSON.parse(Scjson.xml_to_json(xml, omit))).to eq(wire)
    end
  end

  it 'keeps source, data and foreign subtree comments opaque within an inline chart' do
    source = <<~XML
      <scxml xmlns="#{Scjson::XMLNS}" xmlns:x="urn:test"><state><invoke><content>
        <scxml><datamodel><data id="n">42<!--data-hidden--></data></datamodel>
          <!--script-doc--><script>run()<!--source-hidden--></script>
          <x:scxml><!--extension-hidden--><x:state/></x:scxml>
          <!--real--><final id="f"/>
        </scxml>
      </content></invoke></state></scxml>
    XML
    wire = Scjson.xml_to_json(source)
    nested = JSON.parse(wire).dig('state', 0, 'invoke', 0, 'content', 0, 'content', 0)
    expect(nested.dig('script', 0, 'help_text')).to eq(['script-doc'])
    expect(nested.dig('final', 0, 'help_text')).to eq(['real'])
    expect(wire).not_to include('-hidden')
  end

  it 'keeps a namespace-reset lookalike opaque beside a typed machine' do
    source = <<~XML
      <scxml xmlns="#{Scjson::XMLNS}"><state><invoke><content>
        <scxml xmlns=""><!--hidden--><final/></scxml>
        <!--real--><scxml version="1.0"><final id="f"/></scxml>
      </content></invoke></state></scxml>
    XML
    wire = Scjson.xml_to_json(source)
    parts = JSON.parse(wire).dig('state', 0, 'invoke', 0, 'content', 0, 'content')
    expect(parts.first.fetch('qname')).to eq('scxml')
    expect(wire).not_to include('hidden')
    expect(parts.last.fetch('help_text')).to eq(['real'])
  end

  it 'still recognizes inline machines in namespace-free documents' do
    source = '<scxml><state><invoke><content><!--real--><scxml/></content></invoke></state></scxml>'
    nested = JSON.parse(Scjson.xml_to_json(source)).dig('state', 0, 'invoke', 0, 'content', 0, 'content', 0)
    expect(nested.fetch('help_text')).to eq(['real'])
  end

  it 'round-trips two documented machines in one send content block' do
    source = <<~XML
      <scxml xmlns="#{Scjson::XMLNS}"><state id="s"><onentry><send event="go">
        <!--wrapper--><content>
          <!--first--><scxml version="1.0"><state id="a"/></scxml>
          <!--second--><scxml version="1.0"><final id="b"/></scxml>
        </content>
      </send></onentry></state></scxml>
    XML
    wire = Scjson.xml_to_json(source)
    xml = Scjson.json_to_xml(wire)
    doc = Nokogiri::XML(xml) { |cfg| cfg.strict.nonet }
    blocks = doc.xpath('//s:send/s:content', 's' => Scjson::XMLNS)
    expect(blocks.size).to eq(1)
    expect(blocks.first.element_children.map(&:name)).to eq(%w[scxml scxml])
    content = JSON.parse(Scjson.xml_to_json(xml)).dig('state', 0, 'onentry', 0, 'send', 0, 'content')
    expect(content.size).to eq(1)
    expect(content.first.fetch('help_text')).to eq(['wrapper'])
    expect(content.first.fetch('content').map { |chart| chart.fetch('help_text') }).to eq([['first'], ['second']])
  end

  it 'exports an explicitly documented inline machine in send and completion content' do
    nested = { version: 1.0, help_text: ['nested'], final: [{ id: 'done' }] }
    payload = { content: [nested] }
    wire = { state: [{ onentry: [{ send: [{ event: 'go', content: [payload] }] }] }],
             final: [{ donedata: [{ content: payload }] }] }
    doc = Nokogiri::XML(Scjson.json_to_xml(wire.to_json)) { |cfg| cfg.strict.nonet }
    %w[send donedata].each do |tag|
      node = doc.at_xpath("//*[local-name()='#{tag}']/*[local-name()='content']/*[local-name()='scxml']")
      expect(node).not_to be_nil
      expect(node.xpath('preceding-sibling::comment()').map(&:text)).to eq(['nested'])
    end
  end
end
