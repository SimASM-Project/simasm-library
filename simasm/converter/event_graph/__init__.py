"""
Event Graph to SimASM Converter

Converts Event Graph specifications in JSON format to SimASM code.
Based on Schruben (1983) Event Graph methodology and the formal
transformation proof in "Transformation of Event Graphs to ASM".
"""

from .schema import EventGraphSpec
from .converter import EventGraphConverter, convert_eg, convert_eg_from_json
# Structured-operation format (schema_x), not used by the benchmark models.
from .schema_x import PureEventGraphSpec
from .converter_x import PureEventGraphConverter, convert_pure_event_graph

__all__ = [
    "EventGraphSpec",
    "EventGraphConverter",
    "convert_eg",
    "convert_eg_from_json",
    "PureEventGraphSpec",
    "PureEventGraphConverter",
    "convert_pure_event_graph",
]
