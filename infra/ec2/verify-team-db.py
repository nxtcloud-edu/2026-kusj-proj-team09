"""Run as kusj on EC2. Validate only this connection and the db_18 table metadata."""
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


def option(value):
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("Unexpected control character in connection settings.")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def main():
    env = dict(line.split("=", 1) for line in Path("/etc/kusj/backend.env").read_text().splitlines())
    url = urlsplit(env["DATABASE_URL"])
    if (url.scheme != "mysql+pymysql" or url.path != "/db_18" or url.query or url.fragment
            or env["DB_SSL_CA"] != "/etc/kusj/us-east-1-bundle.pem"):
        raise ValueError("Unexpected database settings.")
    settings = {
        "host": url.hostname, "user": unquote(url.username), "password": unquote(url.password),
        "port": str(url.port), "database": "db_18", "ssl-ca": env["DB_SSL_CA"],
    }
    config = "[client]\nssl-verify-server-cert\n" + "".join(
        f"{key}={option(value)}\n" for key, value in settings.items())
    with os.fdopen(os.memfd_create("db-options"), "w+b") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(config.encode())
        stream.seek(0)
        def query(sql):
            stream.seek(0)
            result = subprocess.run(
                ["mariadb", f"--defaults-file=/proc/self/fd/{stream.fileno()}",
                 "--protocol=tcp", "--connect-timeout=8", "--batch", "--skip-column-names"],
                pass_fds=(stream.fileno(),), input=sql, capture_output=True, text=True)
            if result.returncode:
                code = re.search(r"ERROR (\d+)", result.stderr)
                raise RuntimeError("Database check failed (error " + (code[1] if code else "unknown") + ").")
            return result.stdout.splitlines()

        state = query("SET SESSION time_zone='+00:00'; SELECT DATABASE(), @@session.time_zone, "
                      "NOW()=UTC_TIMESTAMP(); SHOW SESSION STATUS LIKE 'Ssl_version'; "
                      "SHOW SESSION STATUS LIKE 'Ssl_cipher';")
        if (len(state) != 3 or state[0] != "db_18\t+00:00\t1"
                or state[1].split("\t")[-1] not in ("TLSv1.2", "TLSv1.3")
                or not state[2].partition("\t")[2]):
            raise RuntimeError("TLS or UTC check failed.")
        print(*state, sep="\n")
        grants = query("SHOW GRANTS FOR CURRENT_USER();")
        for grant in grants:
            match = re.fullmatch(r"GRANT ([A-Z_, ]+) ON (.+?) TO .+", grant)
            if not match:
                print("Additional role or unclassified grant")
                continue
            scope = match[2].replace(chr(96), "").replace("\\_", "_")
            print("Grant:", match[1], "on", scope if scope in ("db_18.*", "*.*") else "additional scope",
                  "(grant option)" if " WITH GRANT OPTION" in grant else "")
        tables = query("SHOW TABLES WHERE Tables_in_db_18 = 'masking_jobs';")
        if tables != ["masking_jobs"]:
            raise RuntimeError("db_18.masking_jobs is absent or invisible.")
        columns = query("SHOW COLUMNS FROM db_18.masking_jobs;")
        print("masking_jobs columns:", ", ".join(row.split("\t")[0] for row in columns))


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, OSError, KeyError) as error:
        sys.exit(str(error) if isinstance(error, RuntimeError) else "Invalid or inaccessible database configuration.")
