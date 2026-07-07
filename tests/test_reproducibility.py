import json
from pathlib import Path

import pytest

from thinkingfabric import registry
from thinkingfabric import reproducibility as reproducibility_lib
from thinkingfabric.reproducibility import (
    ReproducibilityError,
    freeze,
    load_and_validate,
    replay,
    validate_schema,
)
from thinkingfabric.signing import generate_keypair, verify_contract

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_bundled_schema_matches_spec_source_of_truth():
    spec_path = REPO_ROOT / "SPEC" / "reproducibility.schema.json"
    assert json.loads(spec_path.read_text()) == reproducibility_lib.load_schema()


def _valid_manifest(capability_id="time.convert", version="1.0.0"):
    return {
        "manifest_id": "repro.time.convert",
        "version": "1.0.0",
        "capability_id": capability_id,
        "capability_version": version,
        "contract_hash": "a" * 64,
        "arguments": {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"},
        "output_hash": "b" * 64,
        "frozen_at": "2026-01-01T00:00:00Z",
    }


def test_schema_validates_a_well_formed_manifest():
    validate_schema(_valid_manifest())  # no raise


def test_schema_rejects_a_manifest_missing_required_fields():
    with pytest.raises(ReproducibilityError):
        validate_schema({"manifest_id": "repro.x"})


def test_schema_rejects_unknown_top_level_field():
    manifest = _valid_manifest()
    manifest["unexpected"] = "nope"
    with pytest.raises(ReproducibilityError):
        validate_schema(manifest)


def test_schema_accepts_optional_model_block():
    manifest = _valid_manifest()
    manifest["model"] = {"identifier": "openai/gpt-4o-mini", "query": "convert noon UTC to IST", "query_hash": "c" * 64}
    validate_schema(manifest)  # no raise


def test_freeze_executes_for_real_and_produces_a_valid_manifest(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}

    manifest, result = freeze("time.convert", arguments, registry_dir)

    assert result.is_error is False
    assert manifest["capability_id"] == "time.convert"
    assert manifest["capability_version"] == "1.0.0"
    assert manifest["arguments"] == arguments
    assert len(manifest["contract_hash"]) == 64
    assert len(manifest["output_hash"]) == 64
    validate_schema(manifest)  # the manifest freeze() produces is itself schema-valid


def test_freeze_raises_for_unpublished_capability(registry_dir):
    with pytest.raises(ReproducibilityError):
        freeze("not.published.anywhere", {}, registry_dir)


def test_freeze_includes_model_block_when_query_given(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}
    manifest, _ = freeze(
        "time.convert", arguments, registry_dir, model_identifier="openai/gpt-4o-mini", query="convert noon UTC to itself"
    )
    assert manifest["model"]["identifier"] == "openai/gpt-4o-mini"
    assert manifest["model"]["query"] == "convert noon UTC to itself"
    assert len(manifest["model"]["query_hash"]) == 64


def test_freeze_can_record_a_tool_receipt(time_example_path, registry_dir):
    from thinkingfabric.verification import SignedLogVerification

    registry.publish(time_example_path, registry_dir)
    private_key, _ = generate_keypair()
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}

    freeze("time.convert", arguments, registry_dir, record_receipt_key=private_key)

    chain = SignedLogVerification(registry_dir).chain("time.convert", "1.0.0")
    assert len(chain) == 1


def test_replay_of_an_unchanged_capability_is_reproducible(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}

    manifest, _ = freeze("time.convert", arguments, registry_dir)
    outcome = replay(manifest, registry_dir)

    assert outcome.contract_match is True
    assert outcome.output_match is True
    assert outcome.reproducible is True


def test_replay_detects_contract_drift(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}
    manifest, _ = freeze("time.convert", arguments, registry_dir)

    # Simulate the contract changing since freezing: tamper the manifest's
    # own pinned contract_hash rather than the real published contract,
    # since a real re-publish under the same id@version isn't how this
    # registry works (id@version is the storage key) — the manifold this
    # tests is "the hash comparison itself catches drift", not registry
    # semantics for republishing under an unchanged version.
    manifest["contract_hash"] = "0" * 64

    outcome = replay(manifest, registry_dir)
    assert outcome.contract_match is False
    assert outcome.output_match is True
    assert outcome.reproducible is False


def test_replay_detects_output_drift_when_arguments_were_tampered(time_example_path, registry_dir):
    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}
    manifest, _ = freeze("time.convert", arguments, registry_dir)

    # Different arguments -> a genuinely different real output -> output_hash mismatch.
    manifest["arguments"] = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "America/New_York"}

    outcome = replay(manifest, registry_dir)
    assert outcome.output_match is False
    assert outcome.reproducible is False


def test_replay_raises_when_pinned_capability_no_longer_resolves(registry_dir):
    manifest = _valid_manifest(capability_id="never.published", version="9.9.9")
    with pytest.raises(ReproducibilityError):
        replay(manifest, registry_dir)


def test_manifest_can_be_signed_and_verified_with_existing_signing_module(time_example_path, registry_dir):
    from thinkingfabric.signing import sign_contract

    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}
    manifest, _ = freeze("time.convert", arguments, registry_dir)

    private_key, _ = generate_keypair()
    signed = sign_contract(manifest, private_key)
    result = verify_contract(signed)
    assert result.valid is True


def test_load_and_validate_from_file(tmp_path, time_example_path, registry_dir):
    import yaml

    registry.publish(time_example_path, registry_dir)
    arguments = {"time": "12:00", "source_timezone": "UTC", "target_timezone": "UTC"}
    manifest, _ = freeze("time.convert", arguments, registry_dir)

    path = tmp_path / "manifest.yaml"
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")

    loaded = load_and_validate(path)
    assert loaded["capability_id"] == "time.convert"
