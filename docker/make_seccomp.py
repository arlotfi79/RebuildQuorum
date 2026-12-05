"""Write docker/seccomp-sandbox.json: Docker's default seccomp profile plus the few system
calls the rebuild sandbox (bubblewrap, src/rebuild/autoreconf.py) needs.

    python docker/make_seccomp.py PATH/TO/moby/profiles/seccomp/default.json [SYSCALL ...]

Docker's default profile lets a container create namespaces and mount file systems only when
it holds CAP_SYS_ADMIN. bubblewrap needs neither that capability nor root: it creates a user
namespace and works inside it. So this profile allows exactly those calls without the
capability and leaves everything else as Docker ships it. The container gets no extra
capability, and what a process does with these calls is confined to namespaces it creates
itself.

The input is profiles/seccomp/default.json of github.com/moby/moby at the tag named in
SOURCE below; the output is committed, so nobody has to run this to use the image.
"""
import hashlib
import json
import sys

SOURCE = "moby v27.5.1, profiles/seccomp/default.json"
# sha256 of that file's bytes, and of its content as canonical JSON (canonical_sha256 below).
# The second lets a test show, without the source file, that the committed profile is the
# source plus the one rule added here (verification/tests/test_docker.py).
SOURCE_SHA256 = "9c1025c88ccaa517b648da571961838744ea2137f176bfe6a48b21294cae9c76"
SOURCE_CANONICAL_SHA256 = "885442dc08f21f8d60f99ea43d59af88b1c529103815fe24bbf9ce998d3a609d"
RULE_COMMENT_PREFIX = "Rebuild Quorum: "
# clone and unshare create the namespaces; mount, umount2 and pivot_root build the
# sandbox's file system view inside them.
SANDBOX_CALLS = ["clone", "mount", "pivot_root", "umount2", "unshare"]


def canonical_sha256(profile) -> str:
    return hashlib.sha256(json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def main(argv) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    calls = sorted(argv[2:]) or SANDBOX_CALLS
    with open(argv[1], "rb") as f:
        raw = f.read()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        print("not the source this script names (%s): its sha256 differs. For another version of "
              "Docker's profile, change SOURCE and the two digests." % SOURCE, file=sys.stderr)
        return 1
    profile = json.loads(raw)
    if profile.get("defaultAction") != "SCMP_ACT_ERRNO":
        print("unexpected source profile: its default action is not SCMP_ACT_ERRNO", file=sys.stderr)
        return 1
    profile["syscalls"].append({
        "names": calls,
        "action": "SCMP_ACT_ALLOW",
        "comment": RULE_COMMENT_PREFIX + "what bubblewrap needs to build its sandbox in a user "
                   "namespace, allowed without CAP_SYS_ADMIN (docker/make_seccomp.py; "
                   "source: %s)" % SOURCE,
    })
    json.dump(profile, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
