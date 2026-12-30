#!/usr/bin/env bash
# Generate a private Ed25519 CA and PKCS#8 leaf certificates for Bloodmist Peer mTLS 1.3 (AWS-LC Ed25519).
# Usage: ./deploy/gen-mtls-certs.sh [OUT_DIR] [EXTRA_SAN_DNS]
set -euo pipefail

OUT_DIR="${1:-/tmp/bloodmist-mtls}"
EXTRA_DNS="${2:-}"
mkdir -p "$OUT_DIR"
chmod 700 "$OUT_DIR"

SAN="DNS:localhost,DNS:bloodpact-peer,IP:127.0.0.1"
if [ -n "$EXTRA_DNS" ]; then
    SAN="${SAN},DNS:${EXTRA_DNS}"
fi

cat > "$OUT_DIR/ca.cnf" <<EOF
[req]
distinguished_name = dn
x509_extensions = v3_ca
prompt = no
[dn]
CN = bloodmist-cluster-ca
[v3_ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF

cat > "$OUT_DIR/leaf.ext" <<EOF
basicConstraints=CA:FALSE
keyUsage=digitalSignature
extendedKeyUsage=serverAuth,clientAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
subjectAltName=${SAN}
EOF

openssl genpkey -algorithm ED25519 -out "$OUT_DIR/ca.key"
openssl req -x509 -new -key "$OUT_DIR/ca.key" -days 30 -config "$OUT_DIR/ca.cnf" -out "$OUT_DIR/ca.crt"
chmod 600 "$OUT_DIR/ca.key"

issue_leaf() {
    local name="$1"
    openssl genpkey -algorithm ED25519 -out "$OUT_DIR/${name}.key"
    openssl req -new -key "$OUT_DIR/${name}.key" -subj "/CN=${name}" -out "$OUT_DIR/${name}.csr"
    openssl x509 -req -days 30 -in "$OUT_DIR/${name}.csr" \
        -CA "$OUT_DIR/ca.crt" -CAkey "$OUT_DIR/ca.key" -CAcreateserial \
        -extfile "$OUT_DIR/leaf.ext" -out "$OUT_DIR/${name}.crt" 2>/dev/null
    rm -f "$OUT_DIR/${name}.csr"
    chmod 600 "$OUT_DIR/${name}.key"
}

issue_leaf "node"
issue_leaf "edge"
echo "Generated Ed25519 Peer mTLS 1.3 CA & leaf certs in ${OUT_DIR} (SAN=${SAN})"
