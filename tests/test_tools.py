import pytest

from app.schemas.chat import (
    HighlightStructureAction,
    LabContext,
    SetParametersAction,
    ToolCall,
)
from app.schemas.lesson import Model3DOut
from app.services.tools import build_tools, describe_result, validate_call

HEART = Model3DOut.model_validate(
    {
        "key": "heart",
        "engine": "model",
        "scenario": None,
        "name": {"vi": "Cấu tạo tim người"},
        "path": "biology/heart.glb",
        "config": {},
        "structures": [
            {"node": "left-ventricle", "label": {"vi": "Tâm thất trái"}},
            {"node": "right-atrium", "label": {"vi": "Tâm nhĩ phải"}},
        ],
    }
)

LENS = LabContext.model_validate(
    {
        "parameters": [
            {
                "key": "objectDistance",
                "label": "Khoảng cách vật d",
                "kind": "number",
                "value": 25,
                "min": 1,
                "max": 45,
                "unit": "cm",
            },
            {
                "key": "lensType",
                "label": "Loại thấu kính",
                "kind": "choice",
                "value": "converging",
                "options": ["converging", "diverging"],
            },
        ]
    }
)


def call(name: str, arguments: str) -> ToolCall:
    return ToolCall(id="call_0", name=name, arguments=arguments)


def test_tools_match_what_is_on_screen() -> None:
    assert build_tools(None, None) == []
    model_tools = build_tools(HEART, None)
    simulation_tools = build_tools(None, LENS)

    assert [tool["function"]["name"] for tool in model_tools] == ["highlight_structure"]
    node_schema = model_tools[0]["function"]["parameters"]["properties"]["node"]
    assert node_schema["enum"] == ["left-ventricle", "right-atrium"]
    assert "left-ventricle = Tâm thất trái" in model_tools[0]["function"]["description"]

    assert [tool["function"]["name"] for tool in simulation_tools] == ["set_parameters"]
    properties = simulation_tools[0]["function"]["parameters"]["properties"]
    assert properties["objectDistance"]["minimum"] == 1
    assert properties["lensType"]["enum"] == ["converging", "diverging"]


def test_highlight_accepts_only_parts_of_the_model() -> None:
    assert validate_call(
        call("highlight_structure", '{"node": "left-ventricle"}'), HEART, None
    ) == (HighlightStructureAction(node="left-ventricle"))
    assert validate_call(call("highlight_structure", '{"node": "liver"}'), HEART, None) is None
    assert (
        validate_call(call("highlight_structure", '{"node": "left-ventricle"}'), None, None) is None
    )


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('{"objectDistance": 6}', {"objectDistance": 6.0}),
        ('{"objectDistance": "6.5"}', {"objectDistance": 6.5}),
        ('{"objectDistance": 100}', {"objectDistance": 45.0}),
        ('{"lensType": "diverging", "focalLength": 12}', {"lensType": "diverging"}),
    ],
)
def test_set_parameters_keeps_known_keys_and_clamps_numbers(
    arguments: str, expected: dict[str, object]
) -> None:
    assert validate_call(call("set_parameters", arguments), None, LENS) == SetParametersAction(
        values=expected
    )


@pytest.mark.parametrize(
    "arguments",
    ['{"lensType": "concave"}', '{"objectDistance": true}', "not json", '{"unknown": 1}'],
)
def test_set_parameters_rejects_calls_with_nothing_usable(arguments: str) -> None:
    assert validate_call(call("set_parameters", arguments), None, LENS) is None


def test_unknown_tool_is_rejected() -> None:
    assert validate_call(call("delete_everything", "{}"), HEART, LENS) is None


def test_results_describe_the_change_for_the_follow_up_turn() -> None:
    assert describe_result(HighlightStructureAction(node="right-atrium"), HEART, None) == (
        "Đã chọn và tô sáng bộ phận Tâm nhĩ phải trên mô hình."
    )
    assert describe_result(SetParametersAction(values={"objectDistance": 6.0}), None, LENS) == (
        "Đã đặt Khoảng cách vật d = 6.0 cm trong mô phỏng."
    )
    assert describe_result(None, HEART, LENS).startswith("Không thực hiện được")
