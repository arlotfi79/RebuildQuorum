"""Create the key set of the six agents and the harness (D-050).

    python -m scripts.keys init --dir DIR [--force] [--exist-ok] [--split]

Writes one Ed25519 private key per principal, ``DIR/<principal>.key`` (PKCS#8 PEM, mode 0600),
and the trust file ``DIR/trust.json`` with every public key. It refuses to replace an existing
file unless ``--force``; ``--exist-ok`` keeps a complete set whose keys match its trust file and
exits 0 (as the one-shot ``keys`` service of docker-compose.yml does on every start). With
``--split`` each private key goes into a directory of its own, ``DIR/<principal>/<principal>.key``,
and the trust file into ``DIR/trust/trust.json``, so that each can be one Docker volume.

It prints each principal's key fingerprint, never a private key. Without ``--dir`` the key set
goes to ``config.key_dir()`` (RQ_KEY_DIR, default ``output/keys``), where the agents look by default.
"""
from __future__ import annotations

import argparse
import sys

from common import auth, config


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="scripts.keys", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="write a new key set")
    init.add_argument("--dir", default=None, help="where to write it (default: %s)" % config.key_dir())
    init.add_argument("--force", action="store_true", help="replace an existing key set")
    init.add_argument("--exist-ok", action="store_true",
                      help="keep a complete existing key set and exit 0")
    init.add_argument("--split", action="store_true",
                      help="one directory per private key and one for the trust file")
    a = ap.parse_args(argv)
    directory = a.dir or str(config.key_dir())
    try:
        res = auth.write_key_set(directory, force=a.force, split=a.split, exist_ok=a.exist_ok)
    except auth.AuthError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    print("%s key set in %s (trust file %s):" % ("new" if res["created"] else "kept the", directory,
                                                 res["trust"]))
    for name in auth.PRINCIPALS:
        if name in res["keys"]:
            print("  %-12s %s  %s" % (name, res["fingerprints"][name], res["keys"][name]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
