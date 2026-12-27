"""A throwaway certificate authority for the rehearsal's own services."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

OUT = Path("/certs")
Path("/offsite").chmod(0o777)  # the pretend off-site storage accepts the backup user
now = datetime.now(timezone.utc)


def name(value: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def write(path: str, key, certificate) -> None:
    (OUT / f"{path}.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    if key:
        (OUT / f"{path}.key").write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def builder(subject: str, key) -> x509.CertificateBuilder:
    return (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name("Rehearsal CA"))
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(hours=1)).not_valid_after(now + timedelta(days=2)))


if not (OUT / "ca.pem").exists():
    ca = ec.generate_private_key(ec.SECP256R1())
    root = (builder("Rehearsal CA", ca).add_extension(x509.BasicConstraints(True, None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca.public_key()), False)
            .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), True)
            .sign(ca, hashes.SHA256()))
    for host in ("signin.internal", "mail.internal"):
        key = ec.generate_private_key(ec.SECP256R1())
        write(host, key, builder(host, key)
              .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca.public_key()), False)
              .sign(ca, hashes.SHA256()))
    write("ca", None, root)
