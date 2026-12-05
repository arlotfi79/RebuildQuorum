"""Keys and signatures of message profile ``rq/2`` (docs/message-profile.md section 1.3; G-02).

Each principal (the six agents and ``harness``, the operator) has an Ed25519 key pair. Every
message carries one token submessage with subformat ``authentication``, the prefix that
ECMA-430 reserves for authentication tokens, whose content is

    rq-ed25519.<key fingerprint>.<signature>

The signature is Ed25519 over ``canonical(msg)``, in base64url without padding, made with the
private key of the principal that the message's ``meta.sender`` names. The fingerprint is the
first 16 bytes of the SHA-256 of the raw 32-byte public key, in hex. ``canonical`` is the one
definition of the signed bytes.

Key files: ``<dir>/<principal>.key``, a PKCS#8 PEM file with mode 0600, and ``<dir>/trust.json``,
the public key of every principal (``write_key_set``). A ``Keyring`` holds the trust and the
private keys that one process may sign with. ``agent_keyring(name)`` is what an agent runs with
(its own key and the trust file, from RQ_KEY_FILE or RQ_KEY_DIR, and RQ_TRUST_FILE);
``process_keyring()`` is what a process signs with outside a handler: the keyring a running
``LocalCluster`` installed, or else the harness's key from the environment.

This module never writes a private key anywhere but a key file, and a Keyring's repr names
principals and fingerprints only.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import heapq
import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from common import config

__all__ = [
    "PRINCIPALS", "HARNESS", "SCHEME", "TOKEN_SUBFORMAT", "TRUST_FILE", "KEY_SUFFIX",
    "AuthError", "Verification", "Keyring", "SeenIds", "canonical", "is_auth_token",
    "auth_tokens", "fingerprint", "write_key_set", "load_trust", "load_private_key",
    "agent_keyring", "process_keyring", "install", "uninstall",
]

PRINCIPALS = ("release", "quorum", "gate", "rebuilder_a", "rebuilder_b", "rebuilder_c", "harness")
HARNESS = "harness"
SCHEME = "rq-ed25519"
TOKEN_SUBFORMAT = "authentication"  # ECMA-430's reserved prefix (the SDK's enum says "authorization")
TRUST_FILE = "trust.json"
KEY_SUFFIX = ".key"

_FINGERPRINT = re.compile(r"[0-9a-f]{32}\Z")
_BASE64URL = re.compile(r"[A-Za-z0-9_-]+\Z")
_MSG_FIELDS = ("messagetype", "format", "subformat", "content", "label")
_SUB_FIELDS = ("format", "subformat", "content", "label")


class AuthError(Exception):
    """A key or trust file is missing or wrong, or a message cannot be signed."""


# ---------------------------------------------------------------- the signed bytes

def _plain(msg: Any) -> dict:
    if hasattr(msg, "model_dump"):  # an NLIP_Message
        return msg.model_dump(mode="json")
    if isinstance(msg, dict):
        return msg
    raise ValueError("not a message: %s" % type(msg).__name__)


def is_auth_token(sub: Any) -> bool:
    """True for a token submessage whose subformat is ``authentication`` or
    ``authentication_<suffix>`` (case-insensitive). ``sub`` is a dict or an NLIP_SubMessage."""
    if isinstance(sub, dict):
        fmt, subformat = sub.get("format"), sub.get("subformat")
    else:
        fmt, subformat = getattr(sub, "format", None), getattr(sub, "subformat", None)
    fmt = getattr(fmt, "value", fmt)
    if not (isinstance(fmt, str) and fmt.lower() == "token" and isinstance(subformat, str)):
        return False
    s = subformat.lower()
    return s == TOKEN_SUBFORMAT or s.startswith(TOKEN_SUBFORMAT + "_")


def auth_tokens(msg: Any) -> list:
    """Contents of the message's authentication-token submessages, in order."""
    subs = msg.get("submessages") if isinstance(msg, dict) else getattr(msg, "submessages", None)
    return [(s.get("content") if isinstance(s, dict) else s.content)
            for s in subs or [] if is_auth_token(s)] if isinstance(subs, list) else []


def _fields(obj: Any, names: tuple) -> dict:
    if not isinstance(obj, dict):
        raise ValueError("a submessage is not a JSON object")
    out = {k: obj[k] for k in names if obj.get(k) is not None}
    if isinstance(out.get("format"), str):
        out["format"] = out["format"].lower()
    return out


def canonical(msg: Any) -> bytes:
    """The bytes a signature covers (profile section 1.3).

    The NLIP fields of the message (``messagetype``, ``format``, ``subformat``, ``content``,
    ``label``) and of each submessage (``format``, ``subformat``, ``content``, ``label``) in
    their order, every submessage except the authentication tokens, as one compact JSON object:
    keys sorted, no whitespace, UTF-8, non-ASCII characters as they are. A field that is null or
    absent at the message or submessage level is left out, ``format`` is written in lower case
    (the SDK lowers it on receipt), ``submessages`` is left out when none remains, and every
    ``content`` is kept exactly as it is, nulls included. Fields NLIP does not define are not
    covered (the SDK drops them on receipt). Raises ValueError when there is no such form (for
    example a NaN, which JSON cannot carry). ``msg`` is an NLIP_Message or its JSON dict."""
    m = _plain(msg)
    out = _fields(m, _MSG_FIELDS)
    subs = m.get("submessages")
    if subs is not None and not isinstance(subs, list):
        raise ValueError("submessages is not a list")
    kept = [_fields(s, _SUB_FIELDS) for s in subs or [] if not is_auth_token(s)]
    if kept:
        out["submessages"] = kept
    try:
        text = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False)
        return text.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError) as e:
        raise ValueError("the message has no canonical form: %s" % e) from e


# ---------------------------------------------------------------- keys

def _raw_public(key: Ed25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def fingerprint(key: Ed25519PublicKey | Ed25519PrivateKey) -> str:
    """First 16 bytes of the SHA-256 of the raw public key, in hex (32 characters)."""
    pub = key.public_key() if isinstance(key, Ed25519PrivateKey) else key
    return hashlib.sha256(_raw_public(pub)).hexdigest()[:32]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    if not isinstance(text, str) or not _BASE64URL.match(text):
        raise ValueError("not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as e:
        raise ValueError("not base64url") from e


@dataclass(frozen=True)
class Verification:
    """What a signature token shows. ``signer``: the principal whose trusted key the token
    names (None when there is no token, it is malformed, or its key is not in the trust file).
    ``valid``: the signature verifies with that key over ``canonical(msg)``. ``problem``: why
    not, when not valid. That the signer is the message's ``meta.sender`` is checked apart
    (``nlip_io.signature_problem``)."""
    signer: str | None
    valid: bool
    problem: str | None = None


class Keyring:
    """The trust (every principal's public key) and the private keys one process may sign with."""

    def __init__(self, trust: dict[str, Ed25519PublicKey],
                 private: dict[str, Ed25519PrivateKey] | None = None, *, source: str = ""):
        self.trust = dict(trust)
        self._private: dict[str, Ed25519PrivateKey] = {}
        for name, key in (private or {}).items():
            pub = self.trust.get(name)
            if pub is None or _raw_public(pub) != _raw_public(key.public_key()):
                raise AuthError("the private key given for %s is not %s's key in the trust file"
                                % (name, name))
            self._private[name] = key
        self._owner = {fingerprint(k): n for n, k in self.trust.items()}
        self.source = source

    def __repr__(self) -> str:
        return "Keyring(signs as %s; trusts %s%s)" % (
            ", ".join(self.signers) or "nobody", ", ".join(sorted(self.trust)),
            "; from %s" % self.source if self.source else "")

    @property
    def signers(self) -> tuple[str, ...]:
        return tuple(sorted(self._private))

    def can_sign(self, name: str) -> bool:
        return name in self._private

    def owner(self, key_fingerprint: str) -> str | None:
        """The principal whose trusted public key has this fingerprint, or None."""
        return self._owner.get(key_fingerprint)

    def only(self, *names: str) -> "Keyring":
        """The same trust with the private keys of ``names`` alone."""
        missing = [n for n in names if n not in self._private]
        if missing:
            raise AuthError("this keyring holds no private key for %s" % ", ".join(missing))
        return Keyring(self.trust, {n: self._private[n] for n in names}, source=self.source)

    def sign(self, name: str, data: bytes) -> str:
        """The content of an authentication token: ``data`` signed with ``name``'s key."""
        key = self._private.get(name)
        if key is None:
            raise AuthError("cannot sign as %r: this process holds no private key for it (it can "
                            "sign as: %s)" % (name, ", ".join(self.signers) or "nobody"))
        return "%s.%s.%s" % (SCHEME, fingerprint(key), _b64(key.sign(data)))

    def verify(self, msg: Any) -> Verification:
        """Check the message's one authentication token against the trust (see Verification)."""
        try:
            tokens = auth_tokens(msg)
        except AttributeError:
            tokens = []
        if not tokens:
            return Verification(None, False, "no authentication token")
        if len(tokens) > 1:
            return Verification(None, False, "%d authentication tokens" % len(tokens))
        token = tokens[0]
        if not isinstance(token, str):
            return Verification(None, False, "the authentication token is not a string")
        parts = token.split(".")
        if len(parts) != 3:
            return Verification(None, False, "the authentication token is not "
                                             "<scheme>.<key>.<signature>")
        scheme, key_fp, sig = parts
        if scheme != SCHEME:
            return Verification(None, False, "scheme %r is not %s" % (scheme[:40], SCHEME))
        if not _FINGERPRINT.match(key_fp):
            return Verification(None, False, "key fingerprint %r is malformed" % key_fp[:40])
        owner = self._owner.get(key_fp)
        if owner is None:
            return Verification(None, False, "key %s is not in the trust file" % key_fp)
        try:
            raw = _unb64(sig)
        except ValueError:
            return Verification(owner, False, "the signature is not base64url")
        if len(raw) != 64:
            return Verification(owner, False, "the signature is %d bytes, not 64" % len(raw))
        try:
            data = canonical(msg)
        except ValueError as e:
            return Verification(owner, False, str(e))
        try:
            self.trust[owner].verify(raw, data)
        except InvalidSignature:
            return Verification(owner, False, "the signature does not verify with %s's key" % owner)
        return Verification(owner, True)

    # ------------------------------------------------------------ constructors

    @classmethod
    def generate(cls, names: Iterable[str]) -> "Keyring":
        """New key pairs, in memory only, for ``names``; the keyring trusts and holds all of them."""
        private = {n: Ed25519PrivateKey.generate() for n in names}
        return cls({n: k.public_key() for n, k in private.items()}, private, source="generated")

    @classmethod
    def from_files(cls, trust_file: str | os.PathLike, key_files: Iterable[str | os.PathLike] = ()
                   ) -> "Keyring":
        """The trust file and private key files; each key's principal is the one the trust file
        gives its public key."""
        trust = load_trust(trust_file)
        by_key = {_raw_public(k): n for n, k in trust.items()}
        private = {}
        for path in key_files:
            key = load_private_key(path)
            name = by_key.get(_raw_public(key.public_key()))
            if name is None:
                raise AuthError("the private key in %s is not in the trust file %s"
                                % (path, trust_file))
            private[name] = key
        return cls(trust, private, source=str(trust_file))

    @classmethod
    def from_dir(cls, directory: str | os.PathLike, names: Iterable[str] | None = None) -> "Keyring":
        """The key set in ``directory`` (as ``write_key_set`` lays it out): the trust file and
        the private keys of ``names`` (default: every principal whose key file is there)."""
        d = Path(directory)
        trust_path = d / TRUST_FILE
        if names is None:
            names = [n for n in load_trust(trust_path) if (d / (n + KEY_SUFFIX)).exists()]
        return cls.from_files(trust_path, [d / (n + KEY_SUFFIX) for n in names])


# ---------------------------------------------------------------- key files

def _layout(directory: Path, principals: Iterable[str], split: bool) -> tuple[dict[str, Path], Path]:
    if split:
        return ({n: directory / n / (n + KEY_SUFFIX) for n in principals},
                directory / "trust" / TRUST_FILE)
    return {n: directory / (n + KEY_SUFFIX) for n in principals}, directory / TRUST_FILE


def _write(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        n = 0
        while n < len(data):
            n += os.write(fd, data[n:])
    finally:
        os.close(fd)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def trust_document(publics: dict[str, Ed25519PublicKey]) -> dict:
    """The JSON object of a trust file."""
    return {"scheme": SCHEME,
            "keys": {n: {"public_key": _b64(_raw_public(k)), "fingerprint": fingerprint(k)}
                     for n, k in sorted(publics.items())}}


def write_key_set(directory: str | os.PathLike, principals: Iterable[str] = PRINCIPALS, *,
                  force: bool = False, split: bool = False, exist_ok: bool = False) -> dict:
    """Create a new key pair for every principal: ``<dir>/<principal>.key`` (PKCS#8 PEM, mode
    0600) and ``<dir>/trust.json`` (mode 0644). With ``split``, ``<dir>/<principal>/<principal>.key``
    and ``<dir>/trust/trust.json``, one directory per Docker volume.

    Refuses (AuthError) when any of these files exists, unless ``force`` (replace them all) or
    ``exist_ok`` (keep a complete set whose keys match its trust file, and refuse a partial or
    inconsistent one). Returns ``{"created": bool, "trust": path, "keys": {principal: path},
    "fingerprints": {principal: fingerprint}}``."""
    d = Path(directory)
    names = list(dict.fromkeys(principals))
    keys, trust_path = _layout(d, names, split)
    present = [p for p in [*keys.values(), trust_path] if p.exists()]
    if present and not force:
        if exist_ok and len(present) == len(keys) + 1:
            ring = Keyring.from_files(trust_path, keys.values())
            if set(ring.signers) != set(names) or set(ring.trust) != set(names):
                raise AuthError("the key set in %s does not match: the trust file names %s"
                                % (d, ", ".join(sorted(ring.trust))))
            return {"created": False, "trust": trust_path, "keys": keys,
                    "fingerprints": {n: fingerprint(ring.trust[n]) for n in names}}
        raise AuthError("%s already holds %s; pass --force to replace the key set%s"
                        % (d, ", ".join(str(p.relative_to(d)) for p in present),
                           "" if exist_ok else " or --exist-ok to keep a complete one"))
    private = {n: Ed25519PrivateKey.generate() for n in names}
    for n, key in private.items():
        _write(keys[n], key.private_bytes(serialization.Encoding.PEM,
                                          serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()), 0o600)
    publics = {n: k.public_key() for n, k in private.items()}
    doc = trust_document(publics)
    _write(trust_path, (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o644)
    return {"created": True, "trust": trust_path, "keys": keys,
            "fingerprints": {n: fingerprint(k) for n, k in publics.items()}}


def load_trust(path: str | os.PathLike) -> dict[str, Ed25519PublicKey]:
    """The public keys of a trust file, by principal. Raises AuthError for a missing or bad file,
    a key that is not 32 bytes, a fingerprint that does not match, or two principals with one key."""
    p = Path(path)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise AuthError("no trust file at %s" % p) from None
    except (OSError, ValueError) as e:
        raise AuthError("cannot read the trust file %s: %s" % (p, e)) from None
    if not isinstance(doc, dict) or doc.get("scheme") != SCHEME or not isinstance(doc.get("keys"), dict):
        raise AuthError("%s is not a trust file of scheme %s" % (p, SCHEME))
    out, seen = {}, {}
    for name, entry in doc["keys"].items():
        try:
            raw = _unb64(entry["public_key"])
            key = Ed25519PublicKey.from_public_bytes(raw)
        except (KeyError, TypeError, ValueError):
            raise AuthError("%s: the public key of %r is not 32 bytes of base64url" % (p, name)) from None
        fp = entry.get("fingerprint")
        if fp is not None and fp != fingerprint(key):
            raise AuthError("%s: the fingerprint of %r does not match its key" % (p, name))
        if raw in seen:
            raise AuthError("%s: %r and %r have the same key" % (p, seen[raw], name))
        seen[raw] = name
        out[str(name)] = key
    return out


def load_private_key(path: str | os.PathLike) -> Ed25519PrivateKey:
    """An Ed25519 private key from a PKCS#8 PEM file that only its owner can read."""
    p = Path(path)
    try:
        st = os.stat(p)
        data = p.read_bytes()
    except FileNotFoundError:
        raise AuthError("no private key at %s" % p) from None
    except OSError as e:
        raise AuthError("cannot read the private key %s: %s" % (p, e)) from None
    if os.name == "posix" and st.st_mode & 0o077:
        raise AuthError("the private key %s can be read by other users (mode %o); it must be 0600"
                        % (p, st.st_mode & 0o777))
    try:
        key = serialization.load_pem_private_key(data, password=None)
    except (ValueError, TypeError) as e:
        raise AuthError("%s is not an unencrypted PEM private key: %s" % (p, e)) from None
    if not isinstance(key, Ed25519PrivateKey):
        raise AuthError("%s is not an Ed25519 key" % p)
    return key


# ---------------------------------------------------------------- whose keys a process uses

_HOW = ("Create a key set with `make keys` (python -m scripts.keys init --dir output/keys), or "
        "start the agents with scripts.run_local, which makes a key set of its own.")


def agent_keyring(name: str) -> Keyring:
    """The keys an agent runs with: its own private key (RQ_KEY_FILE, else
    ``<RQ_KEY_DIR>/<name>.key``) and the trust file (RQ_TRUST_FILE, else
    ``<RQ_KEY_DIR>/trust.json``). Raises AuthError, with what to do, when either is missing or
    the key is not ``name``'s."""
    key_path = config.key_file() or config.key_dir() / (name + KEY_SUFFIX)
    trust_path = config.trust_file()
    try:
        ring = Keyring.from_files(trust_path, [key_path])
    except AuthError as e:
        raise AuthError("%s. %s" % (e, _HOW)) from None
    if not ring.can_sign(name):
        raise AuthError("the private key in %s is %s's, not %s's"
                        % (key_path, ", ".join(ring.signers), name))
    return ring


_installed: list[Keyring] = []
_installed_lock = threading.Lock()
_env_cache: dict = {}


def install(ring: Keyring) -> None:
    """Make ``ring`` what this process signs with outside a handler, until ``uninstall``
    (LocalCluster does this while it runs; the last one installed wins)."""
    with _installed_lock:
        _installed.append(ring)


def uninstall(ring: Keyring) -> None:
    with _installed_lock:
        for i in range(len(_installed) - 1, -1, -1):
            if _installed[i] is ring:
                del _installed[i]
                break


def _stamp(path: Path):
    try:
        st = os.stat(path)
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), None, None)


def process_keyring() -> Keyring:
    """What this process signs and verifies with outside a handler: the keyring installed last,
    else the key in RQ_KEY_FILE, or ``<RQ_KEY_DIR>/harness.key``, with the trust file.
    Raises AuthError when they cannot be loaded."""
    with _installed_lock:
        if _installed:
            return _installed[-1]
    key_path = config.key_file() or config.key_dir() / (HARNESS + KEY_SUFFIX)
    trust_path = config.trust_file()
    stamp = (_stamp(key_path), _stamp(trust_path))
    ring = _env_cache.get(stamp)
    if ring is None:
        try:
            ring = Keyring.from_files(trust_path, [key_path])
        except AuthError as e:
            raise AuthError("%s. %s" % (e, _HOW)) from None
        _env_cache.clear()
        _env_cache[stamp] = ring
    return ring


# ---------------------------------------------------------------- replays

class SeenIds:
    """Message ids already received, each kept until the time after which its message would be
    refused as too old anyway. Thread-safe."""

    def __init__(self):
        self._until: dict[str, float] = {}
        self._heap: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def first_time(self, message_id: str, until: float, now: float) -> bool:
        """Record ``message_id`` until ``until``; False if it is already recorded."""
        with self._lock:
            while self._heap and self._heap[0][0] < now:
                t, mid = heapq.heappop(self._heap)
                if self._until.get(mid) == t:
                    del self._until[mid]
            if message_id in self._until:
                return False
            self._until[message_id] = until
            heapq.heappush(self._heap, (until, message_id))
            return True

    def __len__(self) -> int:
        with self._lock:
            return len(self._until)
