from thinkingfabric.bom import build_bom
from thinkingfabric.contract import load_and_validate
from thinkingfabric.signing import generate_keypair, sign_contract, verify_contract


def test_build_bom_includes_wrapped_server_component(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    bom = build_bom(contract, registry_dir)
    assert bom["bomFormat"] == "CycloneDX"
    assert bom["metadata"]["component"]["name"] == "time.convert"
    assert bom["metadata"]["component"]["version"] == "1.0.0"
    wraps_components = [c for c in bom["components"] if c["type"] == "application" and "wraps:" in c["bom-ref"]]
    assert len(wraps_components) == 1


def test_build_bom_includes_license_when_declared(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract["license"] = "MIT"
    bom = build_bom(contract, registry_dir)
    assert bom["metadata"]["component"]["licenses"] == [{"license": {"id": "MIT"}}]


def test_build_bom_omits_licenses_when_not_declared(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract.pop("license", None)
    bom = build_bom(contract, registry_dir)
    assert bom["metadata"]["component"]["licenses"] == []


def test_build_bom_includes_model_dependency_component(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract["model_dependency"] = {"name": "gpt-4o-mini", "provider": "openai", "version": "2026-01"}
    bom = build_bom(contract, registry_dir)
    model_components = [c for c in bom["components"] if c["type"] == "machine-learning-model"]
    assert len(model_components) == 1
    assert model_components[0]["name"] == "gpt-4o-mini"
    assert model_components[0]["publisher"] == "openai"


def test_build_bom_includes_training_data_component(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract["training_data_ref"] = "https://example.com/dataset-card"
    bom = build_bom(contract, registry_dir)
    data_components = [c for c in bom["components"] if c["type"] == "data"]
    assert len(data_components) == 1
    assert data_components[0]["description"] == "https://example.com/dataset-card"


def test_build_bom_flags_missing_dependency(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract["dependencies"] = ["not.published.anywhere"]
    bom = build_bom(contract, registry_dir)
    dep_components = [c for c in bom["components"] if c["bom-ref"] == "capability:not.published.anywhere"]
    assert len(dep_components) == 1
    assert "MISSING" in dep_components[0]["description"]
    assert bom["dependencies"] == [{"ref": "time.convert", "dependsOn": ["capability:not.published.anywhere"]}]


def test_build_bom_flags_resolved_dependency(time_example_path, github_example_path, registry_dir):
    from thinkingfabric import registry

    registry.publish(github_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    contract["dependencies"] = ["github.search.code"]
    bom = build_bom(contract, registry_dir)
    dep_components = [c for c in bom["components"] if c["bom-ref"] == "capability:github.search.code"]
    assert "resolved" in dep_components[0]["description"]


def test_bom_with_no_dependencies_has_empty_dependencies_list(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    bom = build_bom(contract, registry_dir)
    assert bom["dependencies"] == []


def test_bom_can_be_signed_and_verified_with_existing_signing_module(time_example_path, registry_dir):
    private_key, _ = generate_keypair()
    contract = load_and_validate(time_example_path)
    bom = build_bom(contract, registry_dir)
    signed_bom = sign_contract(bom, private_key)
    result = verify_contract(signed_bom)
    assert result.valid is True


def test_tampered_bom_fails_verification(time_example_path, registry_dir):
    private_key, _ = generate_keypair()
    contract = load_and_validate(time_example_path)
    bom = build_bom(contract, registry_dir)
    signed_bom = sign_contract(bom, private_key)
    signed_bom["metadata"]["component"]["publisher"] = "someone-else"
    result = verify_contract(signed_bom)
    assert result.valid is False
