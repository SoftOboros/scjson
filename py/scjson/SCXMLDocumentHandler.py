"""
Agent Name: scxml-document-handler

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Utilities for loading, validating, and converting SCXML documents to and from
their JSON representation.  The underlying :class:`~xsdata.formats.dataclass.parsers.XmlParser`
can enforce strict schema checking.  By default unknown XML elements raise an
exception; set ``fail_on_unknown_properties=False`` when instantiating
:class:`SCXMLDocumentHandler` to ignore and skip unrecognised fields during
parsing.
"""

from typing import Optional, Type, Union, Any, get_args, get_origin, ForwardRef
from enum import Enum
from decimal import Decimal
from urllib.request import url2pathname
from urllib.parse import urlsplit
from pathlib import Path
import xmlschema
import json
import sys
from dataclasses import asdict, fields, is_dataclass
from xsdata.formats.dataclass.serializers.config import SerializerConfig
from xsdata.formats.dataclass.parsers import XmlParser
from xsdata.formats.dataclass.parsers.nodes import ElementNode, WildcardNode
from xsdata.formats.dataclass.parsers.config import ParserConfig
from xsdata.formats.dataclass.serializers import XmlSerializer
from xsdata.formats.dataclass.models.generics import AnyElement
from . import dataclasses as dataclasses_module
from .dataclasses import Scxml as Scxml
from .executable_keys import validate_executable_keys
from .execution_order import (
    NAMESPACE, InvalidRegionOrder, InvalidStructuralOrder, MisplacedExecutionOrder,
    canonical_json, capture_order, ordered_state_children, restore_order, validate_order_location,
)
from xml.etree import ElementTree as ET
from xml.etree import ElementInclude
from .comment_promotion import (
    attach_help_text_to_model,
    extract_help_text_from_xml,
    inject_help_text_comments_into_xml,
)


_PROCESSOR_ELEMENTS = frozenset({f"{{{NAMESPACE}}}send", f"{{{NAMESPACE}}}invoke"})


def _validate_processor_attributes(node, attrs) -> None:
    """Check authored attributes on typed elements before model defaults apply."""
    if (isinstance(node, ElementNode) and node.meta.qname in _PROCESSOR_ELEMENTS
            and "type" in attrs and "typeexpr" in attrs):
        name = node.meta.qname.rsplit("}", 1)[-1]
        raise ValueError(f"SCXML <{name}> cannot specify both type and typeexpr")


class _PayloadParser(XmlParser):
    """Bind inline charts as charts and preserve other payload elements as XML."""

    strict_processor_types: bool = False

    def start(self, clazz, queue, objects, qname, attrs, ns_map):
        parent = queue[-1] if queue else None
        if (isinstance(parent, ElementNode)
                and parent.meta.qname == "{http://www.w3.org/2005/07/scxml}content"
                and qname != "{http://www.w3.org/2005/07/scxml}scxml"):
            wildcard = next(var for var in parent.meta.find_children(qname) if var.is_wildcard)
            queue.append(WildcardNode(wildcard, attrs, ns_map, len(objects), self.context.class_type.any_element))
            return
        super().start(clazz, queue, objects, qname, attrs, ns_map)
        if self.strict_processor_types:
            _validate_processor_attributes(queue[-1], attrs)

    def end(self, queue, objects, qname, text, tail):
        bound = super().end(queue, objects, qname, text, tail)
        if bound and qname == "{http://www.w3.org/2005/07/scxml}content" and text and text.isspace():
            for tag, value in reversed(objects):
                if tag == qname:
                    if getattr(value, "expr", None) is None and getattr(value, "content", None) == []:
                        value.content.append(text)
                    break
        return bound


class _SCXMLSerializer(XmlSerializer):
    """Keep the SCJSON processor default implicit in emitted SCXML."""

    @classmethod
    def next_attribute(cls, obj, meta, nillable, xsi_type, ignore_optionals):
        for name, value in super().next_attribute(obj, meta, nillable, xsi_type, ignore_optionals):
            if name == "type" and value == "scxml" and meta.qname in _PROCESSOR_ELEMENTS:
                continue
            yield name, value


def _load_included_file(href, parse, encoding=None):
    """Open local file URIs produced while joining nested XInclude references."""
    uri = urlsplit(href)
    if uri.scheme == "file" and uri.netloc in ("", "localhost"):
        href = url2pathname(uri.path)
    return ElementInclude.default_loader(href, parse, encoding)


class SCXMLDocumentHandler:
    def __init__(
        self,
        model_class: Type = Scxml,
        schema_path: Optional[str] = None,
        pretty: bool = True,
        omit_empty: bool = True,
        fail_on_unknown_properties: bool = True,
        xinclude: str = "preserve",
        xinclude_base_url: Optional[str] = None,
        *,
        strict_processor_types: bool = False,
    ) -> None:
        """Create a new document handler.

        Parameters
        ----------
        model_class: Type, optional
            Root dataclass for the SCXML schema.
        schema_path: str | None, optional
            Optional path to an XML Schema document for validation.
        pretty: bool, optional
            Pretty-print output when serialising.
        omit_empty: bool, optional
            Drop ``None`` or empty containers from JSON output.
        fail_on_unknown_properties: bool, optional
            When ``True`` (default) unexpected XML elements raise an exception
            during parsing.  Set ``False`` to ignore them.
        xinclude: str, optional
            ``"preserve"`` keeps unresolved ``xi:include`` extension elements
            in ``other_element``. ``"resolve"`` applies XML XInclude before
            model parsing.
        xinclude_base_url: str | None, optional
            Base URL or source file path used to resolve relative XInclude
            ``href`` values when ``xinclude`` is ``"resolve"``.

        strict_processor_types: bool, optional
            Reject raw XML send and invoke elements with both type and typeexpr.
            Applies to load and xml_to_json before model defaults are assigned.

        Returns
        -------
        None
        """
        self.model_class = model_class
        self.schema_path = schema_path
        self.parser = _PayloadParser(
            config=ParserConfig(fail_on_unknown_properties=fail_on_unknown_properties)
        )
        self.parser.strict_processor_types = strict_processor_types
        self.serializer = _SCXMLSerializer(
            config=SerializerConfig(
                pretty_print=pretty, encoding="utf-8", xml_declaration=True
            )
        )
        self.schema = xmlschema.XMLSchema(schema_path) if schema_path else None
        self.omit_empty = omit_empty
        if xinclude not in {"preserve", "resolve"}:
            raise ValueError("xinclude must be 'preserve' or 'resolve'")
        self.xinclude = xinclude
        self.xinclude_base_url = xinclude_base_url

    def _resolve(self, cls: type) -> type:
        """Resolve children in the chosen model family, including strict parallels."""
        if isinstance(cls, ForwardRef):
            cls = cls.__forward_arg__
        if isinstance(cls, str):
            module = sys.modules[self.model_class.__module__]
            if hasattr(module, cls):
                return getattr(module, cls)
            return getattr(dataclasses_module, cls)
        return cls

    def validate(self, xml_path: str) -> bool:
        if not self.schema:
            raise ValueError("No schema path provided for validation.")
        return self.schema.is_valid(xml_path)

    def load(self, xml_path: str):
        with open(xml_path, "rb") as f:
            data = f.read()
        model = self.parser.from_bytes(data, self.model_class)
        capture_order(model, data)
        return model

    def dump(self, instance, output_path: str):
        xml_string = self.to_string(instance)
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(xml_string)

    def to_string(self, instance) -> str:
        return restore_order(instance, self.serializer.render(instance, ns_map={None: NAMESPACE}))

    def _fix_decimal(obj):
        if isinstance(obj, Enum):
            return obj.value
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, dict):
            return {k: SCXMLDocumentHandler._fix_decimal(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [SCXMLDocumentHandler._fix_decimal(v) for v in obj]
        return obj

    @staticmethod
    def _remove_empty(obj: Any):
        """Recursively remove keys with None or empty containers."""
        if isinstance(obj, dict):
            return {
                k: SCXMLDocumentHandler._remove_empty(v)
                for k, v in obj.items()
                if v is not None
                and not (isinstance(v, (list, dict)) and len(v) == 0)
            }
        if isinstance(obj, list):
            return [
                SCXMLDocumentHandler._remove_empty(v)
                for v in obj
                if v is not None
                and not (isinstance(v, (list, dict)) and len(v) == 0)
            ]
        return obj

    def xml_to_json(
        self,
        xml_str: str,
        *,
        xinclude: Optional[str] = None,
        xinclude_base_url: Optional[str] = None,
    ) -> str:
        """Convert SCXML string to canonical JSON.

        This method tolerates documents that omit the default SCXML namespace by
        inserting it prior to parsing.  Such files are technically invalid but
        appear in the W3C test suite.

        CONV-F: an SCXML comment-promotion pre-pass runs before namespace
        insertion so element addresses stay stable across the mutation. The
        pre-pass strips comments from the XML; the resulting model receives
        ``help_text`` entries via :func:`attach_help_text_to_model`.
        """
        xinclude_mode = self.xinclude if xinclude is None else xinclude
        if xinclude_mode not in {"preserve", "resolve"}:
            raise ValueError("xinclude must be 'preserve' or 'resolve'")
        # CONV-F pre-pass: extract comments and rewrite ``xml_str`` to be
        # comment-free. We do this BEFORE default-namespace insertion so the
        # local-name-based addresses we compute aren't affected by namespace
        # rewriting.
        xml_str, address_help = extract_help_text_from_xml(xml_str)
        try:
            root = ET.fromstring(xml_str)
        except Exception:
            # Let the parser raise a more descriptive error later
            root = None
        if root is not None and root.tag == "scxml" and "xmlns" not in root.attrib:
            root.attrib["xmlns"] = "http://www.w3.org/2005/07/scxml"
            xml_str = ET.tostring(root, encoding="unicode")
        if xinclude_mode == "resolve" and root is not None:
            base_url = (
                xinclude_base_url
                if xinclude_base_url is not None
                else self.xinclude_base_url
            )
            if base_url and (Path(base_url).is_absolute() or not urlsplit(base_url).scheme):
                directory_base = str(base_url).endswith(("/", "\\"))
                document = str(Path(base_url).resolve())
                if document.startswith("\\\\?\\UNC\\"):
                    document = "\\\\" + document[8:]
                elif document.startswith("\\\\?\\"):
                    document = document[4:]
                base_url = Path(document).as_uri()
                if directory_base and not base_url.endswith("/"):
                    base_url += "/"
            ElementInclude.include(root, loader=_load_included_file, base_url=base_url)
            xml_str = ET.tostring(root, encoding="unicode")
        model = self.parser.from_string(xml_str, self.model_class)
        capture_order(model, xml_str)
        # Attach help_text to the model nodes addressed by the pre-pass.
        attach_help_text_to_model(model, address_help)
        if hasattr(model, "model_dump"):
            data = model.model_dump()
        else:
            data = asdict(model)
        data = SCXMLDocumentHandler._fix_decimal(canonical_json(model, data))
        if self.omit_empty:
            data = SCXMLDocumentHandler._remove_empty(data)
        return json.dumps(data, indent=2)

    def _to_dataclass(self, cls: type, data: Any):
        """Recursively build dataclass instance from dict."""
        cls = self._resolve(cls)
        origin = get_origin(cls)
        if origin is list:
            item_type = self._resolve(get_args(cls)[0])
            return [self._to_dataclass(item_type, x) for x in data]
        if origin is Union:
            for arg in get_args(cls):
                if arg is type(None):
                    continue
                try:
                    return self._to_dataclass(self._resolve(arg), data)
                except (MisplacedExecutionOrder, InvalidStructuralOrder):
                    raise
                except Exception:
                    pass
            return data
        if cls is object:
            if isinstance(data, dict) and "qname" in data:
                return AnyElement(
                    qname=data.get("qname"),
                    text=data.get("text"),
                    tail=data.get("tail"),
                    attributes=data.get("attributes", {}),
                    children=[
                        self._to_dataclass(object, c) if isinstance(c, dict) else c
                        for c in data.get("children", [])
                    ],
                )
            if isinstance(data, dict):
                try:
                    return self._to_dataclass(self._resolve("Scxml"), data)
                except (MisplacedExecutionOrder, InvalidStructuralOrder):
                    raise
                except Exception:
                    pass
            if isinstance(data, list):
                return [self._to_dataclass(object, x) for x in data]
            return data
        if cls is object:
            if isinstance(data, dict) and "qname" in data:
                return AnyElement(
                    qname=data.get("qname"),
                    text=data.get("text"),
                    tail=data.get("tail"),
                    attributes=data.get("attributes", {}),
                    children=[
                        self._to_dataclass(object, c) if isinstance(c, dict) else c
                        for c in data.get("children", [])
                    ],
                )
            if isinstance(data, list):
                return [self._to_dataclass(object, x) for x in data]
            return data
        if is_dataclass(cls):
            validate_order_location(data, cls.__dataclass_fields__)
            kwargs = {}
            post = {}
            for f in fields(cls):
                if f.name not in data:
                    continue
                raw = data[f.name]
                if f.name == "region_order" and not isinstance(raw, list):
                    raise InvalidRegionOrder("region_order must be an array of region kinds")
                if f.name == "state_order" and not isinstance(raw, list):
                    raise InvalidStructuralOrder("state_order must be an array of direct child kinds")
                if f.name == "execution_order":
                    if not isinstance(raw, list) or not all(isinstance(k, str) for k in raw):
                        raise ValueError("execution_order must be an array of child-kind strings")
                if f.name == "elseif" and isinstance(raw, dict):
                    raw = [raw]
                if f.name == "elseif" and raw is None:
                    raw = []
                value = self._to_dataclass(f.type, raw)
                if f.type is Decimal or f.name == "version":
                    try:
                        value = Decimal(str(value))
                    except Exception:
                        pass
                if f.init:
                    # xsdata dataclasses mark some attributes with init=False.
                    # Handle them after instantiation to avoid TypeError.
                    kwargs[f.name] = value
                else:
                    post[f.name] = value
            obj = cls(**kwargs)
            for name, value in post.items():
                setattr(obj, name, value)
            if "region_order" in data or "state_order" in data:
                ordered_state_children(obj)
            return obj
        if isinstance(cls, type) and issubclass(cls, Enum):
            try:
                return cls(data)
            except Exception:
                return data
        return data

    def json_to_xml(self, json_str: str) -> str:
        """Convert stored JSON string to SCXML.

        CONV-F: after xsdata serializes the model, any non-empty
        ``help_text`` entries are re-emitted as leading XML comments via
        :func:`inject_help_text_comments_into_xml`. ``help_text`` itself
        carries xsdata metadata ``{"type": "Ignore"}`` and is therefore not
        serialized by xsdata directly.
        """
        data = json.loads(json_str)
        validate_executable_keys(data)
        if hasattr(self.model_class, "model_validate"):
            model = self.model_class.model_validate(data)
        else:
            model = self._to_dataclass(self.model_class, data)
        xml_str = self.to_string(model)
        return inject_help_text_comments_into_xml(xml_str, model)
