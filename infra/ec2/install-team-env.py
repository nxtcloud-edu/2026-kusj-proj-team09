"""Install the team backend environment on an existing, SSH-pinned EC2 host."""
import argparse
import base64
from pathlib import Path
import subprocess
import sys


INSTALL = r"""
set -euo pipefail
umask 077
dir=/etc/kusj
test "$(stat -c '%U:%G:%a' "$dir")" = root:kusj:750
test ! -L "$dir"
stage=$(mktemp -d "$dir/.prepare.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cat > "$stage/backend.env"
curl --proto '=https' --tlsv1.2 -fsS --max-time 30 \
  https://truststore.pki.rds.amazonaws.com/us-east-1/us-east-1-bundle.pem -o "$stage/us-east-1-bundle.pem"
openssl crl2pkcs7 -nocrl -certfile "$stage/us-east-1-bundle.pem" | openssl pkcs7 -print_certs -noout >/dev/null
grep -q '^-----BEGIN CERTIFICATE-----' "$stage/us-east-1-bundle.pem"
for name in backend.env us-east-1-bundle.pem; do
  if test -e "$dir/$name" || test -L "$dir/$name"; then
    test ! -L "$dir/$name" && test -f "$dir/$name" && cmp -s "$stage/$name" "$dir/$name" ||
      { echo "Existing $name differs; review required." >&2; exit 1; }
  fi
done
for name in us-east-1-bundle.pem backend.env; do
  chown root:kusj "$stage/$name"
  chmod 640 "$stage/$name"
  if ! test -e "$dir/$name"; then ln "$stage/$name" "$dir/$name"; fi
  test "$(stat -c '%U:%G:%a' "$dir/$name")" = root:kusj:640
  stat -c '%U:%G %a %n' "$dir/$name"
done
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dns")
    parser.add_argument("--key", type=Path, default=Path.home() / ".ssh/kusj-dl-18-key.pem")
    parser.add_argument("--env-file", type=Path, default=Path.home() / ".kusj/backend.env")
    args = parser.parse_args()
    encoded = base64.b64encode(INSTALL.encode()).decode("ascii")
    # Only public installer code travels in argv. SSH stdin carries the private file.
    command = f"sudo -n bash -c \"$(echo {encoded} | base64 -d)\""
    with args.env_file.open("rb") as source:
        return subprocess.run(
            ["ssh", "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
             "-o", "ConnectTimeout=15", "-i", str(args.key), "--", f"ec2-user@{args.dns}", command],
            stdin=source,
        ).returncode


if __name__ == "__main__":
    sys.exit(main())
