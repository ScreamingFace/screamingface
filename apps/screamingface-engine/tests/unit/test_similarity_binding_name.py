"""The similarity call binding similarity_N is an attributed operation.

(OME-2183 unit 3, contracts C1.)
"""

from screamingface_engine.benchmarks import operation_outputs
from screamingface_engine.benchmarks.operation_outputs import attribute_operation_outputs
from screamingface_engine.operation_calls import OperationCall
from url4 import RelExpr, Text, expr, render, src


def test_the_similarity_binding_is_an_operation_binding() -> None:
    assert operation_outputs._BINDING.match("similarity_1") is not None
    assert operation_outputs._BINDING.match("similarity_16") is not None
    assert operation_outputs._BINDING.match("similarity_") is None
    assert operation_outputs._BINDING.match("similarity_1_block") is None


def test_a_recorded_similarity_call_is_attributed_to_its_operation() -> None:
    expression = render(
        expr(
            src(
                RelExpr(
                    path="/ensemble/similarity/v1",
                    context=None,
                    intent=Text("{}"),
                    params=(("binding", "similarity_1"),),
                ),
                name="similarity_1",
                weight=0.0,
            ),
            intent=Text("$similarity_1"),
        )
    )
    call = OperationCall(
        path="/ensemble/similarity/v1",
        params=(("binding", "similarity_1"),),
        output="result",
        finish_reason="stop",
        accounting=None,
    )

    operations = attribute_operation_outputs(expression, [call])

    assert operations is not None
    assert [op.operation_id for op in operations] == ["op_similarity_1"]
    assert operations[0].output == "result"
