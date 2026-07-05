from thinkingfabric.signing import generate_keypair
from thinkingfabric.verification import SignedLogVerification


def test_record_creates_a_verifiable_first_receipt(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    receipt = backend.record("time.convert", "1.0.0", {"time": "09:00"}, {"ok": True}, 12.5, private_key)
    assert receipt.prev_receipt_hash == ""
    result = backend.verify_chain("time.convert", "1.0.0")
    assert result.valid is True
    assert result.length == 1


def test_chain_links_successive_receipts(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    r1 = backend.record("time.convert", "1.0.0", {"time": "09:00"}, {"ok": True}, 12.5, private_key)
    r2 = backend.record("time.convert", "1.0.0", {"time": "10:00"}, {"ok": True}, 8.0, private_key)
    assert r2.prev_receipt_hash == r1.receipt_hash()
    result = backend.verify_chain("time.convert", "1.0.0")
    assert result.valid is True
    assert result.length == 2


def test_different_capabilities_have_independent_chains(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    backend.record("time.convert", "1.0.0", {}, {}, 1.0, private_key)
    backend.record("github.search.code", "1.0.0", {}, {}, 1.0, private_key)
    a = backend.chain("time.convert", "1.0.0")
    b = backend.chain("github.search.code", "1.0.0")
    assert len(a) == 1
    assert len(b) == 1
    assert a[0].prev_receipt_hash == ""
    assert b[0].prev_receipt_hash == ""


def test_verify_chain_with_no_receipts_is_valid_and_empty(registry_dir):
    backend = SignedLogVerification(registry_dir)
    result = backend.verify_chain("nothing.recorded", "1.0.0")
    assert result.valid is True
    assert result.length == 0


def test_verify_chain_detects_tampered_field(registry_dir):
    import json

    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    backend.record("time.convert", "1.0.0", {"time": "09:00"}, {"ok": True}, 12.5, private_key)

    log_path = registry_dir / "_receipts.jsonl"
    lines = log_path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["latency_ms"] = 999999.0
    log_path.write_text(json.dumps(tampered) + "\n", encoding="utf-8")

    result = backend.verify_chain("time.convert", "1.0.0")
    assert result.valid is False
    assert "invalid signature" in result.reason


def test_verify_chain_detects_deleted_middle_entry(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    backend.record("time.convert", "1.0.0", {"n": 1}, {}, 1.0, private_key)
    backend.record("time.convert", "1.0.0", {"n": 2}, {}, 1.0, private_key)
    backend.record("time.convert", "1.0.0", {"n": 3}, {}, 1.0, private_key)

    log_path = registry_dir / "_receipts.jsonl"
    lines = log_path.read_text(encoding="utf-8").splitlines()
    del lines[1]  # remove the middle receipt
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = backend.verify_chain("time.convert", "1.0.0")
    assert result.valid is False
    assert "breaks the chain" in result.reason


def test_verify_chain_tolerates_a_torn_last_line(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    backend.record("time.convert", "1.0.0", {}, {}, 1.0, private_key)

    log_path = registry_dir / "_receipts.jsonl"
    with log_path.open("a", encoding="utf-8") as f:
        f.write('{"capability_id": "time.convert", "incomple')  # simulate an interrupted append, no trailing newline

    result = backend.verify_chain("time.convert", "1.0.0")
    assert result.valid is True
    assert result.length == 1


def test_receipt_never_embeds_raw_arguments_or_output(registry_dir):
    private_key, _ = generate_keypair()
    backend = SignedLogVerification(registry_dir)
    receipt = backend.record("time.convert", "1.0.0", {"secret_arg": "sensitive-value-xyz"}, {"secret_out": "also-sensitive"}, 1.0, private_key)
    serialized = str(receipt.to_dict())
    assert "sensitive-value-xyz" not in serialized
    assert "also-sensitive" not in serialized
