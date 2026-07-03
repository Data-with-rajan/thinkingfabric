import copy

import pytest

from thinkingfabric import signing
from thinkingfabric.contract import load_and_validate
from thinkingfabric.schema import validate


def test_sign_then_verify_roundtrip(time_example_path):
    contract = load_and_validate(time_example_path)
    private_key, public_key = signing.generate_keypair()

    signed = signing.sign_contract(contract, private_key)
    assert "signature" in signed
    validate(signed)  # signed contracts must still be schema-valid

    result = signing.verify_contract(signed)
    assert result.valid is True
    assert result.public_key_b64 == signing.public_key_to_b64(public_key)


def test_verify_unsigned_contract_is_not_valid_but_does_not_raise(time_example_path):
    contract = load_and_validate(time_example_path)
    result = signing.verify_contract(contract)
    assert result.valid is False
    assert "no signature" in result.reason


def test_tampering_any_field_invalidates_signature(time_example_path):
    contract = load_and_validate(time_example_path)
    private_key, _ = signing.generate_keypair()
    signed = signing.sign_contract(contract, private_key)

    tampered = copy.deepcopy(signed)
    tampered["economics"]["cost_per_call_usd"] = 999.0
    result = signing.verify_contract(tampered)
    assert result.valid is False
    assert "tampered" in result.reason or "does not match" in result.reason


def test_signing_with_wrong_public_key_fails(time_example_path):
    """Swap in a different (unrelated) public key after signing — verification
    must fail, not silently accept any key that happens to be present."""
    contract = load_and_validate(time_example_path)
    private_key, _ = signing.generate_keypair()
    signed = signing.sign_contract(contract, private_key)

    _, other_public_key = signing.generate_keypair()
    signed["signature"]["public_key"] = signing.public_key_to_b64(other_public_key)

    result = signing.verify_contract(signed)
    assert result.valid is False


def test_unsupported_algorithm_rejected():
    contract = {"signature": {"algorithm": "rsa-9000", "public_key": "x", "value": "y", "signed_at": "z"}}
    result = signing.verify_contract(contract)
    assert result.valid is False
    assert "algorithm" in result.reason


def test_malformed_signature_block_does_not_crash():
    contract = {"signature": {"algorithm": "ed25519", "public_key": "not-valid-base64!!", "value": "also-bad", "signed_at": "z"}}
    result = signing.verify_contract(contract)
    assert result.valid is False


def test_save_and_load_private_key_roundtrip(tmp_path):
    private_key, public_key = signing.generate_keypair()
    key_path = tmp_path / "test.pem"
    signing.save_private_key(private_key, key_path)

    loaded = signing.load_private_key(key_path)
    # sign with the loaded key and confirm it verifies against the original public key
    message = b"round trip check"
    sig = loaded.sign(message)
    public_key.verify(sig, message)  # raises InvalidSignature if the roundtrip failed


def test_load_private_key_rejects_non_ed25519_pem(tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "rsa.pem"
    path.write_bytes(
        rsa_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    with pytest.raises(signing.SignatureError):
        signing.load_private_key(path)


def test_canonical_bytes_ignores_existing_signature_block(time_example_path):
    """Signing must hash over the contract's content, not over a
    previous signature — otherwise re-signing an already-signed contract
    would produce a signature that no longer matches on verify."""
    contract = load_and_validate(time_example_path)
    private_key, _ = signing.generate_keypair()
    signed_once = signing.sign_contract(contract, private_key)
    signed_twice = signing.sign_contract(signed_once, private_key)

    assert signing.verify_contract(signed_twice).valid is True
    assert signing.canonical_bytes(signed_once) == signing.canonical_bytes(contract)
