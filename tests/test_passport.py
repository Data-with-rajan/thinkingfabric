from thinkingfabric import registry, verification
from thinkingfabric.contract import load_and_validate
from thinkingfabric.passport import build_passport, render
from thinkingfabric.signing import generate_keypair


def test_build_passport_aggregates_identity_and_trust(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    passport = build_passport(contract, registry_dir)

    assert passport["capability"] == "time.convert@1.0.0"
    assert passport["trust"]["computed_score"] > 0
    assert passport["trust"]["signature_present"] is False
    assert passport["history"]["success_rate"] is None


def test_build_passport_includes_real_sbom(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    passport = build_passport(contract, registry_dir)
    assert passport["sbom"]["bomFormat"] == "CycloneDX"
    assert passport["sbom"]["metadata"]["component"]["name"] == "time.convert"


def test_build_passport_flags_missing_dependency(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    contract["dependencies"] = ["not.published.anywhere"]
    passport = build_passport(contract, registry_dir)
    assert passport["graph"]["dependencies"]["missing"] == ["not.published.anywhere"]


def test_build_passport_resolves_specialized_by_reverse_lookup(time_example_path, registry_dir, tmp_path):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)

    specific = dict(contract)
    specific["id"] = "time.convert.strict"
    specific["specializes"] = "time.convert"
    specific_path = tmp_path / "specific.capability.yaml"
    import yaml

    specific_path.write_text(yaml.safe_dump(specific, sort_keys=False), encoding="utf-8")
    registry.publish(specific_path, registry_dir)

    passport = build_passport(contract, registry_dir)
    assert passport["graph"]["specialized_by"] == ["time.convert.strict"]


def test_build_passport_reports_receipt_chain(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    private_key, _ = generate_keypair()
    backend = verification.SignedLogVerification(registry_dir)
    backend.record("time.convert", "1.0.0", {"a": 1}, {"b": 2}, 12.3, private_key)

    passport = build_passport(contract, registry_dir)
    assert passport["receipts"]["chain_length"] == 1
    assert passport["receipts"]["verified"] is True


def test_build_passport_no_receipts_yet(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    passport = build_passport(contract, registry_dir)
    assert passport["receipts"]["chain_length"] == 0
    assert passport["receipts"]["verified"] is True  # "no receipts recorded yet" is a valid (empty) chain


def test_render_produces_multiple_tables(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    contract = load_and_validate(time_example_path)
    passport = build_passport(contract, registry_dir)
    tables = render(passport)
    assert len(tables) == 5
