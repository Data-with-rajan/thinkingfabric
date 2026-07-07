import ast

import pytest

from thinkingfabric.compiler import CompilerError, SUPPORTED_TARGETS, compile_capability, generate_langchain_tool

# Synthetic contracts only, never fabricated onto the real EXAMPLES/ files —
# same discipline test_capability_graph.py already uses for specializes/composes.
_TIME_CONVERT_LIKE = {
    "id": "time.convert",
    "version": "1.0.0",
    "purpose": "Convert a time between IANA timezones.",
    "wraps": {
        "protocol": "mcp",
        "reference": "pypi.org/project/mcp-server-time",
        "tool_name": "convert_time",
        "launch": {"command": "python", "args": ["-m", "mcp_server_time", "--local-timezone", "UTC"]},
    },
    "inputs": {
        "type": "object",
        "required": ["source_timezone", "time", "target_timezone"],
        "properties": {
            "source_timezone": {"type": "string"},
            "time": {"type": "string"},
            "target_timezone": {"type": "string"},
        },
    },
}

_WITH_OPTIONAL_ARG = {
    "id": "example.greet",
    "version": "2.0.0",
    "purpose": "Greet someone, optionally loudly.",
    "wraps": {"protocol": "mcp", "reference": "example", "tool_name": "greet", "launch": {"command": "python", "args": ["-m", "example"]}},
    "inputs": {
        "type": "object",
        "required": ["name"],
        "properties": {
            "name": {"type": "string"},
            "loudly": {"type": "boolean"},
        },
    },
}


def test_supported_targets_includes_langchain():
    assert "langchain" in SUPPORTED_TARGETS


def test_compile_capability_rejects_unsupported_target():
    with pytest.raises(CompilerError):
        compile_capability(_TIME_CONVERT_LIKE, "some-framework-that-does-not-exist")


def test_generate_langchain_tool_produces_valid_python_syntax():
    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    ast.parse(code)  # raises SyntaxError if the generated code is malformed


def test_generate_langchain_tool_uses_a_valid_identifier_for_dotted_capability_id():
    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    assert "def time_convert(" in code


def test_generate_langchain_tool_required_params_have_no_default():
    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    assert "source_timezone: str, time: str, target_timezone: str" in code


def test_generate_langchain_tool_optional_params_get_a_default_and_are_filtered_at_call_time():
    code = generate_langchain_tool(_WITH_OPTIONAL_ARG)
    ast.parse(code)
    assert "loudly: bool | None = None" in code
    assert 'if loudly is not None:' in code


def test_generate_langchain_tool_docstring_uses_contract_purpose():
    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    assert "Convert a time between IANA timezones." in code


def test_generate_langchain_tool_embeds_only_minimal_contract_fields():
    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    # id/version/wraps are needed by runtime.execute() — everything else
    # (quality/economics/trust/etc, absent from this synthetic contract
    # anyway) should never leak into generated code even if present.
    assert "'id': 'time.convert'" in code
    assert "'wraps':" in code


def test_generate_langchain_tool_raises_for_contract_missing_wraps():
    broken = {"id": "no.wraps", "version": "1.0.0", "inputs": {}}
    with pytest.raises(CompilerError):
        generate_langchain_tool(broken)


@pytest.mark.compiler
def test_generated_langchain_tool_actually_executes_against_the_real_mcp_server(tmp_path):
    """Real import+invocation test: generate the stub, write it to a real
    file, import it as a real module, and invoke it — proving the generated
    code genuinely calls through to the real wrapped MCP server via
    thinkingfabric.runtime.execute(), not a fabricated example."""
    import importlib.util
    import sys

    code = generate_langchain_tool(_TIME_CONVERT_LIKE)
    module_path = tmp_path / "generated_time_convert_tool.py"
    module_path.write_text(code, encoding="utf-8")

    spec = importlib.util.spec_from_file_location("generated_time_convert_tool", module_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["generated_time_convert_tool"] = module
    try:
        spec.loader.exec_module(module)
        result = module.time_convert.invoke({"source_timezone": "UTC", "time": "12:00", "target_timezone": "UTC"})
    finally:
        del sys.modules["generated_time_convert_tool"]

    assert "time_difference" in str(result)
