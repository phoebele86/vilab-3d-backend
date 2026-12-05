import json
from typing import Any

from app.schemas.chat import (
    ChatAction,
    HighlightStructureAction,
    LabContext,
    LabParameter,
    ParameterValue,
    SetParametersAction,
    ToolCall,
)
from app.schemas.lesson import Model3DOut

HIGHLIGHT_STRUCTURE = "highlight_structure"
SET_PARAMETERS = "set_parameters"


def _function(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


def _parameter_schema(parameter: LabParameter) -> dict[str, Any]:
    unit = f" ({parameter.unit})" if parameter.unit else ""
    description = f"{parameter.label}{unit}"
    match parameter.kind:
        case "number":
            return {
                "type": "number",
                "minimum": parameter.min,
                "maximum": parameter.max,
                "description": description,
            }
        case "choice":
            return {"type": "string", "enum": parameter.options or [], "description": description}
        case "toggle":
            return {"type": "boolean", "description": description}


def build_tools(model: Model3DOut | None, context: LabContext | None) -> list[dict[str, Any]]:
    tools = []
    if model is not None and model.structures:
        parts = "; ".join(f"{item.node} = {item.label.vi}" for item in model.structures)
        tools.append(
            _function(
                HIGHLIGHT_STRUCTURE,
                "Chọn, tô sáng và đưa camera tới một bộ phận trên mô hình 3D đang mở. "
                f"Các bộ phận (mã = tên): {parts}.",
                {
                    "type": "object",
                    "properties": {
                        "node": {"type": "string", "enum": [item.node for item in model.structures]}
                    },
                    "required": ["node"],
                },
            )
        )
    if context is not None and context.parameters:
        tools.append(
            _function(
                SET_PARAMETERS,
                "Đổi thông số của thí nghiệm mô phỏng đang mở. Chỉ truyền các thông số cần đổi.",
                {
                    "type": "object",
                    "properties": {
                        item.key: _parameter_schema(item) for item in context.parameters
                    },
                },
            )
        )
    return tools


def _coerce(parameter: LabParameter, raw: object) -> ParameterValue | None:
    match parameter.kind:
        case "number":
            if isinstance(raw, bool):
                return None
            try:
                number = float(str(raw))
            except ValueError:
                return None
            low = parameter.min if parameter.min is not None else number
            high = parameter.max if parameter.max is not None else number
            return min(max(number, low), high)
        case "choice":
            return raw if isinstance(raw, str) and raw in (parameter.options or []) else None
        case "toggle":
            return raw if isinstance(raw, bool) else None


def _parse_arguments(raw: str) -> dict[str, Any]:
    try:
        arguments = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return arguments if isinstance(arguments, dict) else {}


def validate_call(
    call: ToolCall, model: Model3DOut | None, context: LabContext | None
) -> ChatAction | None:
    arguments = _parse_arguments(call.arguments)
    match call.name:
        case "highlight_structure":
            nodes = {item.node for item in model.structures} if model is not None else set()
            node = arguments.get("node")
            return HighlightStructureAction(node=node) if node in nodes else None
        case "set_parameters":
            parameters = {item.key: item for item in context.parameters} if context else {}
            values = {
                key: value
                for key, raw in arguments.items()
                if key in parameters and (value := _coerce(parameters[key], raw)) is not None
            }
            return SetParametersAction(values=values) if values else None
    return None


def describe_result(
    action: ChatAction | None, model: Model3DOut | None, context: LabContext | None
) -> str:
    match action:
        case HighlightStructureAction(node=node) if model is not None:
            label = next(item.label.vi for item in model.structures if item.node == node)
            return f"Đã chọn và tô sáng bộ phận {label} trên mô hình."
        case SetParametersAction(values=values) if context is not None:
            labels = {item.key: (item.label, item.unit or "") for item in context.parameters}
            changes = ", ".join(
                f"{labels[key][0]} = {value} {labels[key][1]}".strip()
                for key, value in values.items()
            )
            return f"Đã đặt {changes} trong mô phỏng."
    return "Không thực hiện được vì bộ phận hoặc thông số không có trong thí nghiệm này."
