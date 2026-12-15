# frozen_string_literal: true
# Agent Name: ruby-send-delay-tests
# Part of the scjson project.
# Developed by Softoboros Technology Inc.
# Licensed under the BSD 1-Clause License.
#
# CONV-J distinguishes an authored delay from the engine's immediate delivery.

require_relative 'spec_helper'

RSpec.describe 'CONV-J send delay' do
  before do
    expect(NOKOGIRI_AVAILABLE).to be(true), 'These tests require the native Ruby converter'
  end

  def convert(body, omit_empty = true)
    xml = %(<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="s"><state id="s">#{body}</state></scxml>)
    JSON.parse(Scjson.xml_to_json(xml, omit_empty))
  end

  it 'omits only the default processor alias in raw XML' do
    chart = convert(<<~XML)
      <onentry><send type="scxml"/><send typeexpr="p"/><send type="x-host"/>
        <assign location="v" type="replacechildren"/></onentry>
      <invoke type="scxml"/><invoke typeexpr="q"/><invoke type="urn:processor"/>
    XML
    xml = Nokogiri::XML(Scjson.json_to_xml(JSON.generate(chart))) { |cfg| cfg.strict.nonet }
    ns = { 's' => 'http://www.w3.org/2005/07/scxml' }
    [['send', 'p', 'x-host'], ['invoke', 'q', 'urn:processor']].each do |kind, expr, literal|
      items = xml.xpath("//s:#{kind}", ns)
      expect(items.length).to eq(3)
      expect(items[0]['type']).to be_nil
      expect(items[1]['type']).to be_nil
      expect(items[1]['typeexpr']).to eq(expr)
      expect(items[2]['type']).to eq(literal)
    end
    expect(xml.at_xpath('//s:assign', ns)['type']).to eq('replacechildren')
  end

  def exported(document)
    xml = Nokogiri::XML(Scjson.json_to_xml(JSON.generate(document))) { |cfg| cfg.strict.nonet }
    sends = xml.xpath('//*[local-name()="send"]')
    expect(sends.length).to eq(1)
    sends.first
  end

  {
    'entry' => ['<onentry>%s</onentry>', %w[onentry]],
    'exit' => ['<onexit>%s</onexit>', %w[onexit]],
    'transition' => ['<transition event="go">%s</transition>', %w[transition]],
    'if' => ['<onentry><if cond="true">%s</if></onentry>', %w[onentry if_value]],
    'foreach' => ['<onentry><foreach array="items" item="i">%s</foreach></onentry>', %w[onentry foreach]]
  }.each do |label, (wrapper, keys)|
    it "omits an absent delay in #{label}" do
      doc = convert(format(wrapper, '<send event="e"/>'))
      path = keys.flat_map { |key| [key, 0] }
      send_node = doc.dig('state', 0, *path, 'send', 0)
      expect(send_node.fetch('event')).to eq('e')
      expect(send_node).not_to have_key('delay')
      expect(exported(doc).attribute('delay')).to be_nil
    end
  end

  [{ 'eventexpr' => 'name' }, { 'delayexpr' => 'timer' },
   { 'target' => '#_internal' }, { 'target' => '_internal' }].each do |attrs|
    it "preserves #{attrs} without inserting a delay" do
      attributes = attrs.key?('eventexpr') ? attrs : attrs.merge('event' => 'e')
      text = attributes.map { |k, v| %(#{k}="#{v}") }.join(' ')
      [true, false].each do |omit|
        doc = convert("<onentry><send #{text}/></onentry>", omit)
        node = doc.dig('state', 0, 'onentry', 0, 'send', 0)
        expect(node).to include(attributes)
        expect(node).not_to have_key('delay') if omit
        expect(node['delay']).to be_nil
        xml = exported(doc)
        expect(xml.attribute('delay')).to be_nil
        attributes.each { |k, v| expect(xml[k]).to eq(v) }
      end
    end
  end

  ['0s', '2s', '500ms', '', '  '].each do |delay|
    it "retains the exact authored string #{delay.inspect}" do
      doc = convert(%(<onentry><send event="e" delay="#{delay}"/></onentry>))
      expect(doc.dig('state', 0, 'onentry', 0, 'send', 0).fetch('delay')).to eq(delay)
      expect(exported(doc)['delay']).to eq(delay)
    end
  end

  it 'exports null and missing keys without a delay attribute' do
    doc = convert('<onentry><send event="e"/></onentry>')
    node = doc.dig('state', 0, 'onentry', 0, 'send', 0)
    node['delay'] = nil
    expect(exported(doc).attribute('delay')).to be_nil
    node.delete('delay')
    expect(exported(doc).attribute('delay')).to be_nil
  end

  it 'keeps missing and null equivalent in the generated binding' do
    [{}, { 'delay' => nil }, { 'delay' => '0s' }].each do |attrs|
      props = Scjson::Types::SendProps.from_hash(attrs)
      expect(props.delay).to eq(attrs['delay'])
      expect(props.to_hash['delay']).to eq(attrs['delay'])
    end
  end
end
