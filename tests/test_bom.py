from thinkingfabric.bom import build_bom, diff_bom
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


def test_diff_bom_reports_no_drift_for_two_boms_of_the_same_unchanged_contract(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    old_bom = build_bom(contract, registry_dir)
    new_bom = build_bom(contract, registry_dir)  # fresh serialNumber/timestamp, same content otherwise
    diff = diff_bom(old_bom, new_bom)
    assert diff["changed"] is False
    assert diff["metadata_changes"] == {}
    assert diff["added_components"] == []
    assert diff["removed_components"] == []


def test_diff_bom_detects_a_license_change(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    old_bom = build_bom(contract, registry_dir)
    contract["license"] = "Apache-2.0"  # was MIT
    new_bom = build_bom(contract, registry_dir)
    diff = diff_bom(old_bom, new_bom)
    assert diff["changed"] is True
    assert diff["metadata_changes"]["licenses"]["old"] == [{"license": {"id": "MIT"}}]
    assert diff["metadata_changes"]["licenses"]["new"] == [{"license": {"id": "Apache-2.0"}}]


def test_diff_bom_detects_a_newly_added_model_dependency(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    old_bom = build_bom(contract, registry_dir)
    contract["model_dependency"] = {"name": "gpt-4o-mini", "provider": "openai", "version": "2026-01"}
    new_bom = build_bom(contract, registry_dir)
    diff = diff_bom(old_bom, new_bom)
    assert diff["changed"] is True
    assert len(diff["added_components"]) == 1
    assert diff["added_components"][0]["bom-ref"] == "model:gpt-4o-mini"
    assert diff["removed_components"] == []


def test_diff_bom_detects_a_removed_component(time_example_path, registry_dir):
    contract = load_and_validate(time_example_path)
    contract["training_data_ref"] = "https://example.com/dataset-card"
    old_bom = build_bom(contract, registry_dir)
    del contract["training_data_ref"]
    new_bom = build_bom(contract, registry_dir)
    diff = diff_bom(old_bom, new_bom)
    assert diff["changed"] is True
    assert len(diff["removed_components"]) == 1
    assert diff["removed_components"][0]["bom-ref"] == "training-data"


def test_diff_bom_detects_a_changed_dependency_resolution_status(time_example_path, github_example_path, registry_dir):
    from thinkingfabric import registry

    contract = load_and_validate(time_example_path)
    contract["dependencies"] = ["github.search.code"]
    old_bom = build_bom(contract, registry_dir)  # not published yet -> MISSING

    registry.publish(github_example_path, registry_dir)
    new_bom = build_bom(contract, registry_dir)  # now published -> resolved

    diff = diff_bom(old_bom, new_bom)
    assert diff["changed"] is True
    assert len(diff["changed_components"]) == 1
    assert diff["changed_components"][0]["bom-ref"] == "capability:github.search.code"
    assert "MISSING" in diff["changed_components"][0]["old"]["description"]
    assert "resolved" in diff["changed_components"][0]["new"]["description"]
