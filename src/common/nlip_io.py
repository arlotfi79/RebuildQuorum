"""Build, send, serve and trace NLIP messages (docs/message-profile.md, profile ``rq/2``).

Every agent builds and reads messages only through this module, so the SDK pitfalls
(``find_labeled_submessage`` on a message without submessages, ``add_token`` dropping or
misplacing arguments, responses serialised with null fields) and the profile's own rules
(the ``meta`` envelope, the ``error`` part) are handled in one place.

Profile layer
-------------
``new_message`` puts a ``meta`` part (the envelope) on every message: ``profile``,
``message_id``, ``sender``, ``sent_at`` and, on a reply built with ``in_reply_to``, the
request's message_id. ``serve(application, name)`` wraps each session the application
creates: a request without a valid ``meta`` part is answered with an ``error`` part
(``bad_request``) and does not reach the handler; while the handler runs, ``incoming()``
names the request and the serving agent, and ``new_message`` takes the agent's name as the
sender; the handler's reply gets ``in_reply_to``. An ASGI middleware around the app serves
``POST /nlip`` like ``POST /nlip/``, turns the reference server's HTTP 400 (an exception in
the handler) and 422 (a body that is not an NLIP message) into NLIP messages with an
``error`` part, keeping the status, and writes every reply without null fields. ``send``
raises ``NlipError`` for any reply with an ``error`` part, whatever its status, and for a
reply whose ``meta`` does not answer the request.

Deadlines, states, groups and schema ids (G-05 to G-08)
-------------------------------------------------------
``send`` puts ``meta.deadline`` on every request, an absolute Unix time (now plus the timeout;
inside a handler whose request had one, the earlier of the two, and the wait is shortened to
match). The session wrapper refuses a request whose deadline is not a finite number
(``bad_request``) or has passed (``deadline_exceeded``, the handler is not called), and runs the
handler under the deadline: when it passes the handler is cancelled and the reply is an
``error`` part with code ``deadline_exceeded``. Work already handed to a thread runs to its end
and its result is dropped. The client turns that reply into ``NlipTimeout``, the same outcome
as its own timer. Every reply carries ``meta.state`` (``failed`` with an ``error`` part,
``pending`` with a ``pending`` part, else ``done``). ``send_group`` sends N requests as one group
(``meta.group`` ``{"id", "size", "index"}``, one shared deadline) and returns one outcome per
member; the wrapper copies the group into the reply, and the client refuses a reply whose group
differs. ``new_message`` declares the schema id of every payload part in ``meta.schemas``
(``common.schemas.REGISTRY``); the wrapper refuses a part without a declaration or with the id of
another label (``bad_request``), an id it does not know (``unsupported_schema``, the error part
lists the supported ids) and a part that does not validate (``bad_request``); a request of
another profile is ``unsupported_schema``. The middleware refuses a JSON key that NLIP does not
define at the message or submessage level (``bad_request``).

Signatures and access (G-02, G-12)
----------------------------------
Every message is signed (``common.auth``): one token submessage with subformat
``authentication`` carries an Ed25519 signature over the canonical form of the rest of the
message, made with the key of the principal ``meta.sender`` names. ``send(url, msg, *, to)``
sets ``meta.to`` to the recipient's principal name, signs just before posting
(``signed_body``) and accepts a reply only if it is signed by ``to``, its ``meta.sender`` is
``to`` and its ``in_reply_to`` answers the request. ``serve(application, name)`` loads the
agent's own key and the trust file (``auth.agent_keyring``; an agent without them does not
start) and, in the session wrapper, before the handler runs, refuses a request in this order:
a signature that is missing, malformed, by a key not in the trust file, or not the key of
``meta.sender`` (``unauthenticated``); ``meta.to`` that is not this agent (``forbidden``);
``sent_at`` further than RQ_AUTH_MAX_AGE seconds from now (``unauthenticated``); a message_id
already received within that time (``unauthenticated``); a part or operation that this sender
may not send to this agent by ``common.access.RULES`` (``forbidden``, or ``unsupported`` /
``bad_request``). A control message with the operation ``describe`` is answered by the wrapper
itself. Every reply is signed by the serving agent after ``in_reply_to`` is set, error replies
of the middleware included, and every reply to a control message has ``messagetype`` control.

Hooks and the message trace
---------------------------
``serve(..., hooks=...)`` calls each hook with an ``Exchange`` (the parsed request and
response messages, status, timings, sizes) once per exchange on a path under ``/nlip``,
after the response is ready and before it is sent. The default hook, ``trace_hook``,
appends one JSON line to ``config.log_dir() / "nlip_trace.jsonl"``. Each line is written
with a single ``os.write`` on a file descriptor opened with ``O_APPEND``, so the six agent
processes can share one file. Fields of a line:

    ts                 UTC time the response was ready, ISO 8601 with milliseconds
    run_tag            config.run_tag() of the serving process ("" when unset)
    agent              the name passed to serve()
    path               request path as the client sent it (normally "/nlip/")
    status             HTTP status code of the response
    ms                 time spent serving the request, in milliseconds
    release            conversation token of the request, or null
    request            summary of the request (see below)
    response           summary of the response (see below)
    request_problems   check_message(request), [] when valid
    response_problems  check_message(response, release=<request token>,
                       in_reply_to=<request message_id>); for a status other than 200 the
                       list starts with "http <status>"
    request_full,      only when env RQ_TRACE_FULL=1: the request and the response as
    response_full      JSON objects (or, for a body that is not JSON, its text)

A message summary is ``{"messagetype", "text", "labels", "release", "bytes", "message_id",
"in_reply_to", "sender", "error", "signer", "verified"}``: the messagetype, the top-level
content cut to 200 characters (JSON content is dumped first), the labels of the payload
submessages in order (the ``meta`` part is not listed), the conversation token, the body size
in bytes, the three ``meta`` fields (null when absent), the ``error`` part's code (null when
there is none), the principal whose trusted key the signature token names (null when there is
no token or its key is not in the serving agent's trust file), and whether the signature
verifies and is ``meta.sender``'s (null on a path other than the message route, where nothing
is signed). When it does not, ``request_problems`` or ``response_problems`` ends with
``"signature: <why>"``. The response summary of a status other than 200 also has
``"status"``. A body that is not valid JSON has ``"text"`` set to its first 200 characters
and ``"bytes"``, and no other fields.

``read_trace(path)`` returns the lines as dicts; ``summarise_trace(path_or_records)`` counts
exchanges, requests_invalid, responses_invalid (among status 200), non_200 and
token_mismatch (status 200 and response token differs from request token).
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import datetime as _dt
import inspect
import json
import math
import os
import sys
import time
import traceback
import urllib.parse
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx
from nlip_sdk.nlip import AllowedFormats, NLIP_Message, NLIP_SubMessage, ReservedTokens
from nlip_server.server import setup_server
from pydantic import ValidationError

from common import access, auth, config, schemas

__all__ = [
    "NlipError", "NlipTimeout", "NLIP_Message",
    "PROFILE", "META", "ERROR", "ERROR_CODES", "DEFAULT_SENDER", "MESSAGE_PATH",
    "CONTROL", "DESCRIBE", "DESCRIPTION",
    "new_message", "error_message", "error_part", "get_part", "get_meta", "get_release",
    "get_text", "is_control", "check_message", "meta_problems", "send", "signed_body",
    "signature_problem", "current_keys", "fetch_bytes",
    "serve", "incoming", "Incoming", "Exchange", "trace_hook", "trace_record",
    "read_trace", "summarise_trace", "write_trace", "append_jsonl", "trace_path",
    "TRACE_FILE", "send_group", "trace_groups", "stall", "STATES",
]

TRACE_FILE = "nlip_trace.jsonl"
_CUT = 200

PROFILE = "rq/2"
META = "meta"            # label of the envelope part
ERROR = "error"          # label of the error part
MESSAGE_PATH = "/nlip/"  # the message route; "/nlip" is served the same way
DEFAULT_SENDER = auth.HARNESS  # sender of a message built outside a handler
CONTROL = "control"      # messagetype of a control message, and its conversation token
DESCRIBE = "describe"    # the control operation every agent answers itself (G-12)
DESCRIPTION = "description"  # label of the part that answers it
_CORE_META = ("profile", "message_id", "sender", "sent_at", "in_reply_to")
STATES = ("pending", "done", "failed")  # meta.state of a reply (G-06, G-07)
# The fields NLIP defines, at the message level and at the submessage level (G-08).
_MESSAGE_KEYS = frozenset(("messagetype", "format", "subformat", "content", "label", "submessages"))
_SUBMESSAGE_KEYS = frozenset(("format", "subformat", "content", "label"))

# The error vocabulary, with whether the same request may succeed if sent again.
# unauthenticated and forbidden are sent by serve() since D-050 (G-02, G-12);
# deadline_exceeded and unsupported_schema since D-051 (G-06, G-08).
ERROR_CODES = {
    "bad_request": False,         # breaks the profile or a payload schema, or is not NLIP
    "unsupported": False,         # well formed, but carries nothing this agent handles
    "internal": True,             # the agent failed while handling the request
    "unauthenticated": False,     # the sender could not be established
    "forbidden": False,           # the sender may not ask for this
    "deadline_exceeded": True,    # the request's deadline passed
    "unsupported_schema": False,  # a payload or profile version the agent does not know
}


class NlipError(Exception):
    """A failed NLIP exchange.

    ``status`` is the HTTP status, or None if no response came back. ``detail`` is the
    ``error`` part's message, or a description of what was wrong with the reply. ``code``
    and ``retryable`` come from the ``error`` part and are None when the reply had none
    (no reply, a reply that is not NLIP, a reply that does not answer the request).
    ``reply`` is the NLIP message that carried the ``error`` part, or None. ``supported`` is
    the ``error`` part's list of supported schema ids or profiles (``unsupported_schema``), else None.
    """

    def __init__(self, detail: str, status: int | None = None, *, code: str | None = None,
                 retryable: bool | None = None, reply: NLIP_Message | None = None,
                 supported: list | None = None):
        self.status = status
        self.detail = str(detail)
        self.code = code
        self.retryable = retryable
        self.reply = reply
        self.supported = supported
        super().__init__(self.detail if status is None else "HTTP %d: %s" % (status, self.detail))


class NlipTimeout(NlipError):
    """No response within the timeout: the client's own timer ran out (``code`` None), or the
    server answered ``deadline_exceeded`` first (``code`` set). ``detail`` is the same text in
    both cases."""


# ---------------------------------------------------------------- the envelope

@dataclass(frozen=True)
class Incoming:
    """The request a handler is answering: the serving agent's name, the request's
    message_id and its whole ``meta`` part (unknown keys included)."""
    agent: str
    message_id: str
    meta: dict


_INCOMING: contextvars.ContextVar[Incoming | None] = contextvars.ContextVar("rq_incoming",
                                                                            default=None)


def incoming() -> Incoming | None:
    """The request being handled, inside a handler run by serve(); None elsewhere."""
    return _INCOMING.get()


# The serving agent's keyring while its handler runs, so that send() signs as that agent.
_KEYS: contextvars.ContextVar[auth.Keyring | None] = contextvars.ContextVar("rq_keys", default=None)


def current_keys() -> auth.Keyring:
    """The keys send() signs and verifies with: the serving agent's inside a handler run by
    serve(), else ``auth.process_keyring()`` (a running LocalCluster's harness key, or the
    harness key from the environment). Raises auth.AuthError when there are none."""
    k = _KEYS.get()
    return k if k is not None else auth.process_keyring()


def _declarations(labels) -> dict:
    """``{label: schema id}`` for the labels the schema registry names (lower case)."""
    out = {}
    for label in labels:
        sid = schemas.schema_id(str(label))
        if sid is not None:
            out[str(label).lower()] = sid
    return out


def _envelope(sender: str | None, in_reply_to: str | None, extra: dict | None) -> dict:
    if sender is None:
        cur = _INCOMING.get()
        sender = cur.agent if cur is not None else DEFAULT_SENDER
    env = {"profile": PROFILE, "message_id": uuid.uuid4().hex, "sender": str(sender),
           "sent_at": time.time()}
    if in_reply_to is not None:
        env["in_reply_to"] = str(in_reply_to)
    for k, v in (extra or {}).items():
        if k in _CORE_META:
            raise ValueError("meta key %r is set by new_message, not by the caller" % k)
        env[str(k)] = v
    return env


def _meta_sub(env: dict) -> NLIP_SubMessage:
    return NLIP_SubMessage(format=AllowedFormats.structured, subformat="JSON", content=env,
                           label=META)


# ---------------------------------------------------------------- building and reading

def new_message(text: str, release: str | None, *, parts: dict[str, dict] | None = None,
                messagetype: str | None = None, sender: str | None = None,
                in_reply_to: str | None = None, meta: dict | None = None) -> NLIP_Message:
    """Text message plus the ``meta`` part, one labelled ``structured``/``JSON`` submessage
    per item of ``parts``, and a ``token``/``conversation`` submessage carrying ``release``.

    ``release=None`` adds no token (only for replies to a request that carried none).
    Each part must be a dict: NLIP content cannot be a list, so wrap lists in a dict.
    ``sender`` defaults to the serving agent inside a handler and to ``DEFAULT_SENDER``
    elsewhere. ``meta`` adds optional envelope keys; it cannot set the core keys. The envelope
    declares the schema id of every part whose label ``common.schemas.REGISTRY`` names, in
    ``meta.schemas`` (a ``meta`` that sets ``schemas`` itself replaces the declaration).
    """
    msg = NLIP_Message(messagetype=messagetype, format=AllowedFormats.text.value,
                       subformat="english", content=str(text))
    env = _envelope(sender, in_reply_to, None)
    declared = _declarations(parts or {})
    if declared:
        env["schemas"] = declared
    for k, v in (meta or {}).items():
        if k in _CORE_META:
            raise ValueError("meta key %r is set by new_message, not by the caller" % k)
        env[str(k)] = v
    msg.add_submessage(_meta_sub(env))
    for label, content in (parts or {}).items():
        if not isinstance(content, dict):
            raise TypeError("part %r must be a dict, not %s (wrap lists in a dict)"
                            % (label, type(content).__name__))
        if str(label).lower() == META:
            raise ValueError("the label %r is reserved for the envelope" % META)
        msg.add_submessage(NLIP_SubMessage(format=AllowedFormats.structured, subformat="JSON",
                                           content=content, label=str(label)))
    if release is not None:
        # Built directly: add_token() drops the label and add_conversation_token() can raise
        # on a top-level token (decisions D-005).
        msg.add_submessage(NLIP_SubMessage(format=AllowedFormats.token,
                                           subformat=ReservedTokens.conv.value,
                                           content=str(release)))
    return msg


def error_part(code: str, message: str, retryable: bool | None = None,
               extra: dict | None = None) -> dict:
    """Content of an ``error`` part: ``{"code", "message", "retryable"}``. ``retryable``
    defaults to the code's entry in ERROR_CODES. ``extra`` adds keys: ``unsupported_schema``
    carries ``supported`` (the ids or profiles the agent supports) and, for a payload part,
    ``label``."""
    if code not in ERROR_CODES:
        raise ValueError("unknown error code %r (one of %s)" % (code, ", ".join(ERROR_CODES)))
    out = {"code": code, "message": str(message),
           "retryable": ERROR_CODES[code] if retryable is None else bool(retryable)}
    out.update(extra or {})
    return out


def error_message(text: str, release: str | None, message: str, *, code: str = "bad_request",
                  retryable: bool | None = None, sender: str | None = None,
                  in_reply_to: str | None = None, extra: dict | None = None) -> NLIP_Message:
    """A failure reply: text plus the part ``error`` ``{"code", "message", "retryable"}``
    (and the ``extra`` keys, see ``error_part``)."""
    return new_message(text, release, parts={ERROR: error_part(code, message, retryable, extra)},
                       sender=sender, in_reply_to=in_reply_to)


def _as_message(msg: Any) -> NLIP_Message | None:
    if isinstance(msg, NLIP_Message):
        return msg
    if isinstance(msg, dict):
        try:
            return NLIP_Message.model_validate(msg)
        except ValidationError:
            return None
    return None


def get_part(msg: NLIP_Message | dict | None, label: str) -> dict | None:
    """Content of the first ``structured`` submessage labelled ``label`` (case-insensitive) whose
    content is a dict, or None. Safe on messages with no submessages."""
    m = _as_message(msg)
    if m is None or not m.submessages or label is None:
        return None
    want = str(label).lower()
    for sub in m.submessages:
        if (sub.label is not None and sub.label.lower() == want
                and sub.format == AllowedFormats.structured and isinstance(sub.content, dict)):
            return sub.content
    return None


def get_meta(msg: NLIP_Message | dict | None) -> dict | None:
    """Content of the ``meta`` part, or None. A dict that is not a valid NLIP message is
    searched as raw JSON."""
    m = _as_message(msg)
    if m is not None:
        return get_part(m, META)
    return _meta_from_raw(msg)


def _message_id(msg: Any) -> str | None:
    meta = get_meta(msg)
    mid = meta.get("message_id") if isinstance(meta, dict) else None
    return mid if isinstance(mid, str) and mid else None


def _is_conv_token(fmt: Any, subformat: Any) -> bool:
    f = fmt.value if isinstance(fmt, AllowedFormats) else fmt
    return (isinstance(f, str) and f.lower() == "token"
            and isinstance(subformat, str) and subformat.lower() == ReservedTokens.conv.value)


def _conv_tokens(m: NLIP_Message) -> list:
    """Conversation tokens at top level and in submessages, in that order (as the server finds them)."""
    out = []
    if _is_conv_token(m.format, m.subformat):
        out.append(m.content)
    for sub in m.submessages or []:
        if _is_conv_token(sub.format, sub.subformat):
            out.append(sub.content)
    return out


def get_release(msg: NLIP_Message | dict | None) -> str | None:
    """Content of the (first) conversation token, or None."""
    m = _as_message(msg)
    if m is None:
        return _token_from_raw(msg) if isinstance(msg, dict) else None
    toks = _conv_tokens(m)
    return toks[0] if toks and isinstance(toks[0], str) else None


def get_text(msg: NLIP_Message | dict | None) -> str:
    """Top-level text content, or ``""``."""
    m = _as_message(msg)
    if m is None:
        return ""
    if isinstance(m.format, str) and m.format.lower() == "text" and isinstance(m.content, str):
        return m.content
    return ""


def is_control(msg: NLIP_Message | dict | None) -> bool:
    m = _as_message(msg)
    return bool(m is not None and m.messagetype and m.messagetype.lower() == CONTROL)


def _labelled(m: NLIP_Message, label: str) -> list[NLIP_SubMessage]:
    return [s for s in m.submessages or [] if isinstance(s.label, str) and s.label.lower() == label]


def _payload_labels(m: NLIP_Message) -> list[str]:
    """Labels of the payload parts, lower case, in order: every labelled submessage except the
    ``meta`` part and tokens."""
    return [s.label.lower() for s in m.submessages or []
            if isinstance(s.label, str) and s.label.lower() != META and s.format != AllowedFormats.token]


def _json_parts(m: NLIP_Message) -> dict:
    out = {}
    for s in m.submessages or []:
        if (isinstance(s.label, str) and s.format == AllowedFormats.structured
                and isinstance(s.content, dict)):
            out.setdefault(s.label.lower(), s.content)
    return out


def _nonempty_str(v: Any) -> bool:
    return isinstance(v, str) and v != ""


def _is_number(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _group_problem(g: Any) -> str | None:
    """Why ``g`` is not a ``meta.group`` (``{"id", "size", "index"}``), or None."""
    if not isinstance(g, dict) or set(g) != {"id", "size", "index"}:
        return "meta group is not an object with id, size and index"
    gid, size, idx = g["id"], g["size"], g["index"]
    if not _nonempty_str(gid):
        return "meta group id is not a non-empty string"
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (size, idx)) or size < 1:
        return "meta group size is not an integer of at least 1 or its index is not an integer"
    if not 0 <= idx < size:
        return "meta group index %d is outside the group of %d" % (idx, size)
    return None


def meta_problems(obj: Any, *, in_reply_to: str | None = None) -> list[str]:
    """Problems with the ``meta`` part of ``obj`` (an NLIP_Message or a dict). Unknown keys
    are allowed. With ``in_reply_to``, the part must answer that message_id. A ``deadline`` must
    be a finite number, a ``group`` an object ``{"id", "size", "index"}`` and a ``state`` one
    of ``STATES``; ``schemas`` must map labels to strings."""
    m = _as_message(obj)
    if m is None:
        return ["not an NLIP_Message"]
    subs = _labelled(m, META)
    if not subs:
        return ["no meta part"]
    if len(subs) > 1:
        return ["%d meta parts" % len(subs)]
    sub = subs[0]
    if sub.format != AllowedFormats.structured or not isinstance(sub.content, dict):
        return ["meta part is not a structured JSON object"]
    meta = sub.content
    out = []
    if meta.get("profile") != PROFILE:
        out.append("meta profile is %r, not %r" % (meta.get("profile"), PROFILE))
    for key in ("message_id", "sender"):
        if not _nonempty_str(meta.get(key)):
            out.append("meta %s is missing or not a non-empty string" % key)
    t = meta.get("sent_at")
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t):
        out.append("meta sent_at is missing or not a number")
    if "in_reply_to" in meta and not _nonempty_str(meta["in_reply_to"]):
        out.append("meta in_reply_to is not a non-empty string")
    elif in_reply_to is not None and meta.get("in_reply_to") != in_reply_to:
        out.append("meta in_reply_to %r differs from expected %r" % (meta.get("in_reply_to"), in_reply_to))
    if "deadline" in meta and not _is_number(meta["deadline"]):
        out.append("meta deadline is not a finite number")
    if "group" in meta:
        why = _group_problem(meta["group"])
        if why:
            out.append(why)
    if "state" in meta and meta["state"] not in STATES:
        out.append("meta state %r is not one of %s" % (meta["state"], ", ".join(STATES)))
    if "schemas" in meta:
        sch = meta["schemas"]
        if not isinstance(sch, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                for k, v in sch.items()):
            out.append("meta schemas is not an object of label to schema id")
    return out


def _error_problems(m: NLIP_Message) -> list[str]:
    subs = _labelled(m, ERROR)
    if not subs:
        return []
    if len(subs) > 1:
        return ["%d error parts" % len(subs)]
    c = subs[0].content
    if subs[0].format != AllowedFormats.structured or not isinstance(c, dict):
        return ["error part is not a structured JSON object"]
    out = []
    if c.get("code") not in ERROR_CODES:
        out.append("error code %r is not in the vocabulary" % (c.get("code"),))
    if not isinstance(c.get("message"), str):
        out.append("error message is missing or not a string")
    if not isinstance(c.get("retryable"), bool):
        out.append("error retryable is missing or not a boolean")
    return out


def check_message(obj: Any, *, release: str | None = None,
                  in_reply_to: str | None = None) -> list[str]:
    """Problems found in ``obj`` (a dict or an NLIP_Message). Empty means a valid NLIP_Message
    with exactly one conversation token (equal to ``release`` when given), a valid ``meta``
    part (answering ``in_reply_to`` when given) and, if it has one, a valid ``error`` part."""
    if isinstance(obj, NLIP_Message):
        m = obj
    elif isinstance(obj, dict):
        try:
            m = NLIP_Message.model_validate(obj)
        except ValidationError as e:
            errs = e.errors()
            where = "; ".join("%s: %s" % (".".join(str(p) for p in er.get("loc", ())), er.get("msg"))
                              for er in errs[:3])
            return ["not an NLIP_Message (%d validation errors: %s)" % (len(errs), where)]
    else:
        return ["not an NLIP_Message (got %s)" % type(obj).__name__]
    problems = []
    toks = _conv_tokens(m)
    if not toks:
        problems.append("no conversation token")
    elif len(toks) > 1:
        problems.append("%d conversation tokens" % len(toks))
    if toks and not isinstance(toks[0], str):
        problems.append("conversation token is not a string")
    elif toks and release is not None and toks[0] != release:
        problems.append("conversation token %r differs from expected %r" % (toks[0], release))
    problems += meta_problems(m, in_reply_to=in_reply_to)
    problems += _error_problems(m)
    return problems


# ---------------------------------------------------------------- transport

def signature_problem(msg: Any, keys: auth.Keyring | None = None, *,
                      signer: str | None = None) -> str | None:
    """Why the signature of ``msg`` does not show who sent it, or None when it does: it must
    verify with a trusted key (``keys``, default current_keys()) that belongs to the
    principal ``meta.sender`` names, and with ``signer`` that principal must be ``signer``."""
    v = (keys if keys is not None else current_keys()).verify(msg)
    return _bound_problem(msg, v, signer)


def _bound_problem(msg: Any, v: auth.Verification, signer: str | None = None) -> str | None:
    if not v.valid:
        return v.problem
    meta = get_meta(msg)
    sender = meta.get("sender") if isinstance(meta, dict) else None
    if sender != v.signer:
        return "signed with %s's key, but meta sender is %r" % (v.signer, sender)
    if signer is not None and v.signer != signer:
        return "signed by %s, not by %s" % (v.signer, signer)
    return None


def _sign_dict(body: dict, keys: auth.Keyring, signer: str) -> dict:
    body["submessages"] = [s for s in body.get("submessages") or [] if not auth.is_auth_token(s)]
    token = keys.sign(signer, auth.canonical(body))
    body["submessages"].append({"format": AllowedFormats.token.value,
                                "subformat": auth.TOKEN_SUBFORMAT, "content": token})
    return body


def _sign_message(m: NLIP_Message, keys: auth.Keyring, signer: str) -> NLIP_Message:
    """Sign ``m`` in place as ``signer``, replacing any authentication token it carries."""
    m.submessages = [s for s in m.submessages or [] if not auth.is_auth_token(s)]
    token = keys.sign(signer, auth.canonical(m))
    m.submessages.append(NLIP_SubMessage(format=AllowedFormats.token,
                                         subformat=auth.TOKEN_SUBFORMAT, content=token))
    return m


def signed_body(msg: NLIP_Message | dict, to: str, *, keys: auth.Keyring | None = None,
                deadline: float | None = None, group: dict | None = None) -> Any:
    """The JSON body that ``send`` posts for ``msg``: a copy with ``meta.to`` set to ``to`` (and
    ``meta.deadline`` and ``meta.group`` when those are given) and
    a signature token made with the key of the principal ``meta.sender`` names (from ``keys``,
    default current_keys()). Any authentication token already in it is replaced; the caller's
    message is not changed. A body without exactly one ``meta`` part that names a sender is
    returned as it is, unsigned (there is nothing to sign it as; the server refuses it).
    Raises ValueError when ``meta.to`` is already set to another principal, and
    auth.AuthError when the keys hold no private key for the sender."""
    if not isinstance(to, str) or not to:
        raise ValueError("to must name the recipient's principal, not %r" % (to,))
    body = msg.to_dict() if isinstance(msg, NLIP_Message) else copy.deepcopy(msg)
    subs = body.get("submessages") if isinstance(body, dict) else None
    metas = [s for s in subs if isinstance(s, dict) and isinstance(s.get("label"), str)
             and s["label"].lower() == META] if isinstance(subs, list) else []
    meta = metas[0].get("content") if len(metas) == 1 else None
    if not isinstance(meta, dict) or not _nonempty_str(meta.get("sender")):
        return body
    if meta.get("to") not in (None, to):
        raise ValueError("meta to is %r, but the message is being sent to %r" % (meta["to"], to))
    meta["to"] = to
    if deadline is not None:
        meta["deadline"] = deadline
    if group is not None:
        meta["group"] = dict(group)
    return _sign_dict(body, keys if keys is not None else current_keys(), meta["sender"])


def _parent_deadline() -> float | None:
    """The deadline of the request being handled (inside a handler run by serve()), or None."""
    cur = _INCOMING.get()
    d = cur.meta.get("deadline") if cur is not None else None
    return float(d) if _is_number(d) else None


async def send(url: str, msg: NLIP_Message, timeout: float = 60.0, *, to: str,
               keys: auth.Keyring | None = None) -> NLIP_Message:
    """POST ``msg`` to ``url + "/nlip/"``, addressed and signed (``signed_body``), and return
    the reply as an NLIP_Message. ``to`` is the recipient's principal name, the agent whose
    URL ``url`` is; ``keys`` default to current_keys().

    The request carries ``meta.deadline``, the absolute time ``timeout`` seconds from now (a
    deadline already in ``msg``'s ``meta`` is kept). Inside a handler whose own request had a
    deadline, the earlier of the two is sent and the wait is shortened to match.

    Raises NlipTimeout when no reply arrives within ``timeout`` seconds, and when the reply is
    an ``error`` part with code ``deadline_exceeded`` (the server's deadline passed first; the
    exception has ``code`` set and the same ``detail``); NlipError on a connection failure
    (status None); on a reply that is not signed by ``to`` (code None);
    on a reply with an ``error`` part, whatever its status (``code``, ``detail``,
    ``retryable`` and ``reply`` from that part); on a reply whose ``meta`` answers another
    message (misdirected or stale); on a status-200 reply without a valid ``meta`` part
    answering ``msg`` or whose ``meta.sender`` is not ``to``; on a reply declaring a schema id
    that is not in ``common.schemas.REGISTRY`` (code ``unsupported_schema``); on any other
    non-200 status (``detail`` is the server's ``detail`` string when the body is not NLIP);
    and on a 200 body that is not an NLIP_Message (status 200).
    """
    return await _send(url, msg, timeout, to=to, keys=keys, deadline=None, group=None)


async def _send(url: str, msg: NLIP_Message, timeout: float, *, to: str,
                keys: auth.Keyring | None, deadline: float | None,
                group: dict | None) -> NLIP_Message:
    target = url.rstrip("/") + MESSAGE_PATH
    ring = keys if keys is not None else current_keys()
    now = time.time()
    if deadline is None:
        preset = (get_meta(msg) or {}).get("deadline")
        deadline = float(preset) if _is_number(preset) else now + timeout
    wait = float(timeout)
    parent = _parent_deadline()
    if parent is not None:  # deadline propagation: never wait beyond the caller's own deadline
        deadline = min(deadline, parent)
        wait = min(wait, max(parent - now, 0.0))
    shown = timeout if wait >= timeout else wait
    gone = "no reply from %s within %gs" % (target, shown)
    if wait <= 0:
        raise NlipTimeout("%s (the deadline of the request being handled has passed)" % gone,
                          code="deadline_exceeded", retryable=True)
    body = signed_body(msg, to, keys=ring, deadline=deadline, group=group)
    want = _message_id(body)

    async def _post():
        # trust_env=False: agents talk on localhost; a proxy from the environment must not apply.
        async with httpx.AsyncClient(timeout=httpx.Timeout(wait), trust_env=False) as client:
            return await client.post(target, json=body)

    try:
        r = await asyncio.wait_for(_post(), wait)
    except (asyncio.TimeoutError, httpx.TimeoutException) as e:
        raise NlipTimeout(gone) from e
    except httpx.HTTPError as e:
        raise NlipError("%s: %s" % (type(e).__name__, e or "request failed")) from e
    return _read_reply(r, want, to, ring, group=group, gone=gone)


async def send_group(requests, timeout: float = 60.0, *, keys: auth.Keyring | None = None) -> list:
    """Send N requests as one group (G-05) and return one outcome per member, in order: the
    reply (an NLIP_Message) or the NlipError the exchange raised. A failed member is a result,
    not an exception.

    ``requests`` is a sequence of ``(url, msg, to)``, each as for ``send``. The members share a
    new group id and one absolute deadline, ``timeout`` seconds from now (shortened inside a
    handler like ``send``'s); member i carries ``meta.group`` ``{"id", "size", "index": i}``.
    The members run concurrently and are separate signed exchanges: the group is the shared id
    and deadline, not a broadcast, and the members do not see each other's messages. Each reply
    must carry the request's group back or ``send`` refuses it."""
    reqs = list(requests)
    if not reqs:
        return []
    ident = uuid.uuid4().hex
    deadline = time.time() + timeout
    parent = _parent_deadline()
    if parent is not None:
        deadline = min(deadline, parent)

    async def member(i: int, url: str, msg: NLIP_Message, to: str):
        group = {"id": ident, "size": len(reqs), "index": i}
        try:
            return await _send(url, msg, timeout, to=to, keys=keys, deadline=deadline, group=group)
        except NlipError as e:
            return e

    return list(await asyncio.gather(*[member(i, *r) for i, r in enumerate(reqs)]))


def _declaration_problem(meta: Any) -> str | None:
    """The first declared schema id in ``meta.schemas`` that the registry does not know."""
    decl = meta.get("schemas") if isinstance(meta, dict) else None
    for label, sid in (decl.items() if isinstance(decl, dict) else ()):
        if sid not in schemas.supported_ids(label):
            return "the reply declares schema %r for %r, which is not one of %s" % (
                sid, label, ", ".join(schemas.supported_ids(label)) or "none")
    return None


def _read_reply(r: httpx.Response, want: str | None, to: str, keys: auth.Keyring, *,
                group: dict | None = None, gone: str = "no reply before the deadline") -> NLIP_Message:
    try:
        reply = NLIP_Message.model_validate(r.json())
    except (ValueError, ValidationError) as e:
        if r.status_code != 200:  # a server outside the profile (FastAPI's own error body)
            raise NlipError(_error_detail(r), status=r.status_code) from e
        raise NlipError("reply is not an NLIP_Message: %s" % str(e)[:300], status=200) from e
    v = keys.verify(reply)
    if not v.valid:
        raise NlipError("reply is not signed by %s: %s" % (to, v.problem), status=r.status_code)
    if v.signer != to:
        raise NlipError("reply is signed by %s, not by %s" % (v.signer, to), status=r.status_code)
    meta = get_meta(reply)
    got = meta.get("in_reply_to") if isinstance(meta, dict) else None
    if want is not None and got is not None and got != want:
        raise NlipError("reply answers message %r, not %r (misdirected or stale)" % (got, want),
                        status=r.status_code)
    err = get_part(reply, ERROR)
    if err is not None:
        code = err.get("code") if isinstance(err.get("code"), str) else None
        text = err.get("message")
        if not isinstance(text, str):
            text = err.get("reason") if isinstance(err.get("reason"), str) else json.dumps(err)[:1000]
        retry = err.get("retryable") if isinstance(err.get("retryable"), bool) else None
        if code == "deadline_exceeded":  # the same outcome as the client's own timer
            raise NlipTimeout(gone, status=r.status_code, code=code, retryable=retry, reply=reply)
        sup = err.get("supported") if isinstance(err.get("supported"), list) else None
        raise NlipError(text, status=r.status_code, code=code, retryable=retry, reply=reply,
                        supported=sup)
    if r.status_code != 200:
        raise NlipError(get_text(reply) or "no error part", status=r.status_code)
    reply_group = meta.get("group") if isinstance(meta, dict) else None
    if reply_group != group:  # an error reply may lack it (the server could not read the request)
        raise NlipError("reply's group %r differs from the request's %r" % (reply_group, group),
                        status=200)
    problems = meta_problems(reply)
    if problems:
        raise NlipError("reply has no valid meta part: %s" % "; ".join(problems), status=200)
    if meta.get("sender") != to:
        raise NlipError("reply's meta sender is %r, but it is signed by %s"
                        % (meta.get("sender"), to), status=200)
    if want is not None and got != want:
        raise NlipError("reply does not answer message %r (in_reply_to %r)" % (want, got), status=200)
    why = _declaration_problem(meta)
    if why is not None:
        raise NlipError(why, status=200, code="unsupported_schema", reply=reply,
                        supported=None)
    return reply


def _error_detail(r: httpx.Response) -> str:
    # The reference server turns an exception in execute into {"detail": "<str(exc)>"}
    # (HTTP 400) and a bad body into {"detail": [ ... ]} (HTTP 422); neither is an NLIP
    # message. Our servers replace both with an NLIP error reply; other servers may not.
    try:
        d = r.json()
        if isinstance(d, dict) and "detail" in d:
            det = d["detail"]
            return det if isinstance(det, str) else json.dumps(det)[:1000]
    except ValueError:
        pass
    return r.text[:1000]


def fetch_bytes(url: str) -> bytes:
    """Read a ``file://`` URL or a plain local path. Other schemes are refused."""
    s = str(url)
    if s.startswith("file:"):
        p = urllib.parse.urlparse(s)
        if p.netloc not in ("", "localhost"):
            raise ValueError("file URL with a remote host: %r" % s)
        path = urllib.parse.unquote(p.path)
    elif "://" in s:
        raise ValueError("only file:// URLs and local paths are supported: %r" % s)
    else:
        path = s
    with open(path, "rb") as f:
        return f.read()


# ---------------------------------------------------------------- serving

@dataclass
class Exchange:
    """One exchange on a path under ``/nlip``, as a hook sees it.

    ``request`` and ``response`` are the parsed messages, or None for a body that is not an
    NLIP message (then ``request_body`` / ``response_body`` hold the raw bytes). On the
    message route ``response`` is always a message: the reply as sent. ``request_auth`` and
    ``response_auth`` are what each message's signature token shows (``auth.Verification``,
    against the serving agent's trust file), or None where nothing was checked (a body that
    is not a message, a path other than the message route).
    """
    agent: str
    path: str
    method: str
    status: int
    started: float          # time.time() when the request arrived
    finished: float         # time.time() when the response was ready
    ms: float               # serving time in milliseconds (monotonic clock)
    request: NLIP_Message | None
    response: NLIP_Message | None
    request_bytes: int
    response_bytes: int
    request_body: bytes
    response_body: bytes
    request_auth: auth.Verification | None = None
    response_auth: auth.Verification | None = None


class _State:
    """What the session wrapper hands to the middleware for one exchange."""

    def __init__(self):
        self.request: NLIP_Message | None = None
        self.response: NLIP_Message | None = None
        self.request_auth: auth.Verification | None = None
        self.refused: tuple[str, str] | None = None  # the middleware answered without the app


class _Guard:
    """One agent's side of the profile's checks (``serve``): its name, its keys, its entry
    of the access table, and the message ids it has received."""

    def __init__(self, name: str, keys: auth.Keyring, rules: dict):
        self.name, self.keys, self.rules = name, keys, rules
        self.seen = auth.SeenIds()

    def refusal(self, msg: NLIP_Message, v: auth.Verification,
                now: float | None = None) -> tuple[str, str] | None:
        """``(code, reason)`` for a request with a valid ``meta`` part that this agent refuses,
        in the order of the module doc; None when it may be handled."""
        why = _bound_problem(msg, v)
        if why is not None:
            return "unauthenticated", why
        meta = get_meta(msg)
        if meta.get("to") != self.name:
            return "forbidden", "meta to is %r, not %r" % (meta.get("to"), self.name)
        now = time.time() if now is None else now
        limit = config.auth_max_age()
        age = now - meta["sent_at"]
        if abs(age) > limit:
            return "unauthenticated", ("sent_at is %.0f s %s this agent's clock; the limit is %g s"
                                       % (abs(age), "behind" if age > 0 else "ahead of", limit))
        if not self.seen.first_time(meta["message_id"], meta["sent_at"] + limit, now):
            return "unauthenticated", "message %s was received before (a replay)" % meta["message_id"]
        return access.refusal(self.rules, self.name, meta["sender"], control=is_control(msg),
                              labels=_payload_labels(msg), token=get_release(msg),
                              parts=_json_parts(msg))

    def supported(self, label: str) -> list[str]:
        """The schema ids this agent takes for a payload part."""
        return schemas.supported_ids(label)

    def schema_refusal(self, msg: NLIP_Message) -> tuple[str, str, dict] | None:
        """``(code, reason, extra)`` for a request whose payload parts this agent cannot take
        by their schema ids, None when it may be handled (G-08), in this order: a part without a
        declaration in ``meta.schemas`` or declared with the id of another label
        (``bad_request``); an id this agent does not know for the label (``unsupported_schema``,
        ``extra`` lists the ids it supports); a part that does not validate against its model
        (``bad_request``, the text of the handlers' own check)."""
        raw = (get_meta(msg) or {}).get("schemas")
        decl = {k.lower(): v for k, v in raw.items()} if isinstance(raw, dict) else {}
        parts = [s for s in msg.submessages or []
                 if isinstance(s.label, str) and s.label.lower() != META
                 and s.format != AllowedFormats.token]
        for sub in parts:
            label = sub.label.lower()
            sid = decl.get(label)
            if sid is None:
                return "bad_request", "part %r has no schema declared in meta schemas" % label, {}
            if not sid.startswith("rq.%s/" % label):
                return "bad_request", ("part %r is declared with schema %r, which is the id of "
                                       "another label" % (label, sid)), {}
            if sid not in self.supported(label):
                sup = self.supported(label)
                return "unsupported_schema", (
                    "%s does not know schema %r for the part %r; it supports %s"
                    % (self.name, sid, label, ", ".join(sup) or "none")), {"label": label, "supported": sup}
        for sub in parts:
            label = sub.label.lower()
            if sub.format != AllowedFormats.structured or not isinstance(sub.content, dict):
                return "bad_request", "part %r is not a structured JSON object" % label, {}
            try:
                schemas.validate_part(label, decl[label], sub.content)
            except ValidationError as e:  # the handlers' own text, then the fields at fault
                where = "; ".join("%s: %s" % (".".join(str(p) for p in er.get("loc", ())), er.get("msg"))
                                  for er in e.errors()[:3])
                return "bad_request", "invalid %s: %s (%s)" % (label, str(e).splitlines()[0], where), {}
        return None

    def describe(self) -> dict:
        """The content of the ``description`` part (G-12): what the agent takes, from whom, and
        with which schema ids (G-08)."""
        d = {"agent": self.name, "profile": PROFILE, "scheme": auth.SCHEME,
             "max_age_s": config.auth_max_age(),
             "errors": {c: {"retryable": r} for c, r in ERROR_CODES.items()}}
        d.update(access.description(self.rules))
        for kind in ("parts", "control"):
            for label, entry in d[kind].items():
                entry["schemas"] = self.supported(label)
        return d


_EXCHANGE: contextvars.ContextVar[_State | None] = contextvars.ContextVar("rq_exchange", default=None)

Hook = Callable[[Exchange], Any]


def serve(application, name: str, *, hooks: Iterable[Hook] | None = None,
          keys: auth.Keyring | None = None, rules: dict | None = None):
    """``setup_server(application)`` plus the profile layer and the exchange hooks (default:
    the message trace, ``trace_hook``; pass ``hooks=()`` for none). Returns the FastAPI app.

    ``keys``: what the agent verifies requests with and signs replies with; it must hold the
    agent's own private key. Default ``auth.agent_keyring(name)``, from the environment; when
    the key or the trust file is missing or wrong, the agent does not start (SystemExit with
    the reason). ``rules``: the agent's entry of the access table, default
    ``access.RULES[name]``."""
    if keys is None:
        try:
            keys = auth.agent_keyring(name)
        except auth.AuthError as e:
            raise SystemExit("%s cannot start: %s" % (name, e)) from None
    if not keys.can_sign(name):
        raise SystemExit("%s cannot start: its keyring holds no private key for %s" % (name, name))
    rules = access.rules_for(name) if rules is None else access.checked(rules)
    guard = _Guard(name, keys, rules)
    _wrap_sessions(application, guard)
    app = setup_server(application)
    app.add_middleware(_ProfileMiddleware, guard=guard,
                       hooks=tuple((trace_hook,) if hooks is None else hooks))
    return app


def _wrap_sessions(application, guard: _Guard) -> None:
    create = getattr(application.create_session, "_rq_original", application.create_session)

    def create_session():
        s = create()
        if inspect.isawaitable(s):
            async def later():
                return _profiled(await s, guard)
            return later()
        return _profiled(s, guard)

    create_session._rq_original = create
    application.create_session = create_session


def _foreign_profile(msg: NLIP_Message) -> str | None:
    """The ``meta.profile`` of a request that has exactly one structured ``meta`` part naming a
    profile other than ``rq/2``, else None."""
    subs = _labelled(msg, META)
    if len(subs) != 1 or not isinstance(subs[0].content, dict):
        return None
    p = subs[0].content.get("profile")
    return p if isinstance(p, str) and p != PROFILE else None


def _profiled(session, guard: _Guard):
    """Wrap the session's correlated_execute (which calls execute and echoes the token)."""
    run = session.correlated_execute
    name = guard.name

    def refuse(msg, code, why, extra=None):
        return error_message("%s refused this request: %s." % (name, why), get_release(msg),
                             why, code=code, sender=name, in_reply_to=_message_id(msg), extra=extra)

    async def correlated_execute(msg):
        state = _EXCHANGE.get()
        v = guard.keys.verify(msg)
        if state is not None:
            state.request, state.request_auth = msg, v
        problems = meta_problems(msg)
        foreign = _foreign_profile(msg)
        refused = (None if problems else guard.refusal(msg, v))
        meta = get_meta(msg) if not problems else None
        schema_refused = (guard.schema_refusal(msg) if meta is not None and refused is None
                          else None)
        deadline = meta.get("deadline") if meta is not None else None
        if foreign is not None:  # a profile this agent does not speak (G-08)
            why = "meta profile is %r; this agent speaks %r" % (foreign, PROFILE)
            rsp = refuse(msg, "unsupported_schema", why, {"supported": [PROFILE]})
        elif problems:
            why = "; ".join(problems)
            rsp = error_message("%s cannot accept this request: %s." % (name, why), get_release(msg),
                                why, code="bad_request", sender=name, in_reply_to=_message_id(msg))
        elif refused is not None:
            rsp = refuse(msg, *refused)
        elif schema_refused is not None:
            rsp = refuse(msg, *schema_refused)
        elif deadline is not None and deadline <= time.time():  # G-06
            rsp = refuse(msg, "deadline_exceeded", "the deadline passed %.3f s before this request "
                         "was handled" % (time.time() - deadline))
        elif is_control(msg) and _payload_labels(msg) == [DESCRIBE]:
            rsp = new_message(access.summary_text(name, guard.rules), get_release(msg),
                              parts={DESCRIPTION: guard.describe()}, sender=name,
                              in_reply_to=_message_id(msg))
        else:
            ctx = _INCOMING.set(Incoming(name, meta["message_id"], dict(meta)))
            keys_ctx = _KEYS.set(guard.keys)
            try:
                rsp = await _run_by_deadline(run, msg, deadline, guard, meta)
            finally:
                _KEYS.reset(keys_ctx)
                _INCOMING.reset(ctx)
            if isinstance(rsp, NLIP_Message):
                _stamp_reply(rsp, meta["message_id"], name)
        if isinstance(rsp, NLIP_Message):
            _finish_reply(rsp, guard, control=is_control(msg), request_meta=get_meta(msg))
            if state is not None:
                state.response = rsp
        return rsp

    session.correlated_execute = correlated_execute
    return session


async def _run_by_deadline(run, msg, deadline, guard: _Guard, meta: dict):
    """The handler's reply, or an ``error`` reply with code ``deadline_exceeded`` when the
    request's deadline passes first (G-06). The handler is cancelled when the deadline passes;
    work it handed to a thread runs to its end and the result is dropped. A handler that
    swallows the cancellation and finishes late has its reply dropped as well."""
    if deadline is None:
        return await run(msg)
    try:
        async with asyncio.timeout(max(deadline - time.time(), 0.0)) as scope:
            rsp = await run(msg)
        expired = scope.expired()
    except TimeoutError:
        if not scope.expired():  # the handler's own timeout, not ours
            raise
        expired = True
    if not expired:
        return rsp
    why = "the handler did not finish before the deadline (%.3f s ago)" % (time.time() - deadline)
    return error_message("%s did not answer in time: %s." % (guard.name, why), get_release(msg), why,
                         code="deadline_exceeded", sender=guard.name,
                         in_reply_to=meta["message_id"])


def _state_of(rsp: NLIP_Message) -> str:
    """``meta.state`` of a reply, from its parts: ``failed`` with an ``error`` part, ``pending``
    with a ``pending`` part, else ``done`` (G-06, G-07)."""
    labels = set(_payload_labels(rsp))
    return "failed" if ERROR in labels else "pending" if "pending" in labels else "done"


def _merge_meta(rsp: NLIP_Message, **fields) -> None:
    subs = _labelled(rsp, META)
    if len(subs) == 1 and isinstance(subs[0].content, dict):
        subs[0].content = dict(subs[0].content, **fields)


def _finish_reply(rsp: NLIP_Message, guard: _Guard, *, control: bool,
                  request_meta: dict | None = None) -> NLIP_Message:
    """The last step before a reply leaves: it gets its ``meta.state`` (G-06) and the request's
    ``meta.group`` (G-05); a control message answers a control message (G-12); and the serving
    agent signs it (G-02)."""
    fields = {"state": _state_of(rsp)}
    group = request_meta.get("group") if isinstance(request_meta, dict) else None
    if group is not None and _group_problem(group) is None:
        fields["group"] = dict(group)
    else:  # a reply carries the request's group and no other
        for sub in _labelled(rsp, META):
            if isinstance(sub.content, dict):
                sub.content = {k: v for k, v in sub.content.items() if k != "group"}
    _merge_meta(rsp, **fields)
    if control:
        rsp.messagetype = CONTROL
    return _sign_message(rsp, guard.keys, guard.name)


def _stamp_reply(rsp: NLIP_Message, request_id: str, name: str) -> None:
    """Set ``in_reply_to`` on the reply's ``meta`` and make the serving agent its ``sender``;
    give it a ``meta`` part of its own when it has none, several, or the request's (a handler
    that echoes the request)."""
    subs = _labelled(rsp, META)
    if (len(subs) == 1 and isinstance(subs[0].content, dict)
            and subs[0].content.get("message_id") != request_id):
        subs[0].content = dict(subs[0].content, in_reply_to=request_id, sender=name)
        return
    rsp.submessages = [s for s in rsp.submessages or [] if not any(s is x for x in subs)]
    env = _envelope(name, request_id, None)
    declared = _declarations(_payload_labels(rsp))
    if declared:
        env["schemas"] = declared
    rsp.submessages.insert(0, _meta_sub(env))


async def _read_body(receive) -> bytes | None:
    chunks = []
    while True:
        m = await receive()
        if m["type"] == "http.disconnect":
            return None
        if m["type"] == "http.request":
            chunks.append(m.get("body", b""))
            if not m.get("more_body", False):
                return b"".join(chunks)


class _ProfileMiddleware:
    """ASGI middleware for every path under ``/nlip``: serves ``/nlip`` as ``/nlip/``; on
    the message route turns every reply into a signed NLIP message without null fields (an
    ``error`` part for any status other than 200); runs the hooks."""

    def __init__(self, app, guard: _Guard, hooks: tuple):
        self.app, self.guard, self.agent, self.hooks = app, guard, guard.name, hooks

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope.get("type") == "http" else ""
        if not (path == "/nlip" or path.startswith("/nlip/")):
            return await self.app(scope, receive, send)
        if path == "/nlip":  # G-10: no 307 redirect to the trailing slash
            scope = dict(scope, path=MESSAGE_PATH, raw_path=MESSAGE_PATH.encode())
        started, t0 = time.time(), time.monotonic()
        req_body = await _read_body(receive)
        if req_body is None:  # the client went away before sending its body
            return
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": req_body, "more_body": False}
            return await receive()

        status, headers, chunks = 500, [], []

        async def capture(message):
            nonlocal status, headers
            if message["type"] == "http.response.start":
                status, headers = message["status"], list(message.get("headers") or [])
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        state = _State()
        reset = _EXCHANGE.set(state)
        unknown = _unknown_keys(req_body) if scope["path"] == MESSAGE_PATH else None
        try:
            if unknown is not None:  # G-08: the SDK would drop these silently
                status = 200
                state.refused = ("bad_request", "the request has a JSON key that NLIP does not "
                                 "define: %s" % unknown)
            else:
                await self.app(scope, replay, capture)
        except Exception:  # turned into an NLIP error reply below, like any other failure
            traceback.print_exc(file=sys.stderr)
            body = b'{"detail": "Internal Server Error"}'
            status, chunks = 500, [body]
            headers = [(b"content-type", b"application/json"),
                       (b"content-length", str(len(body)).encode())]
        finally:
            _EXCHANGE.reset(reset)
        rsp_body = b"".join(chunks)
        request = state.request if state.request is not None else _message_from_body(req_body)
        req_auth = rsp_auth = None
        if scope["path"] == MESSAGE_PATH:
            response = _reply_as_sent(self.guard, status, rsp_body, req_body, state)
            rsp_body = response.to_json().encode("utf-8")
            headers = [(k, v) for k, v in headers
                       if k.lower() not in (b"content-length", b"content-type")]
            headers += [(b"content-type", b"application/json"),
                        (b"content-length", str(len(rsp_body)).encode())]
            req_auth = state.request_auth
            if req_auth is None and request is not None:
                req_auth = self.guard.keys.verify(request)
            rsp_auth = self.guard.keys.verify(response)
        else:  # another route of the SDK (/nlip/upload/): passed through unchanged, unsigned
            response = _message_from_body(rsp_body)
        ex = Exchange(agent=self.agent, path=path, method=scope.get("method", ""), status=status,
                      started=started, finished=time.time(), ms=(time.monotonic() - t0) * 1000.0,
                      request=request, response=response, request_bytes=len(req_body),
                      response_bytes=len(rsp_body), request_body=req_body, response_body=rsp_body,
                      request_auth=req_auth, response_auth=rsp_auth)
        for hook in self.hooks:
            try:
                res = hook(ex)
                if inspect.isawaitable(res):
                    await res
            except Exception as e:  # a hook must never break an exchange
                print("nlip hook %s failed: %r" % (getattr(hook, "__name__", hook), e), file=sys.stderr)
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": rsp_body})


def _unknown_keys(body: bytes) -> str | None:
    """A description of the JSON keys in a message body that NLIP does not define, at the message
    level and in each submessage (not inside ``content``), or None when there are none or the
    body is not a JSON message at all (the SDK's own check answers that)."""
    try:  # json.loads, not _parse_json: the trace is built without parsing bodies again
        obj = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    found = ["%r" % k for k in obj if k not in _MESSAGE_KEYS]
    subs = obj.get("submessages")
    for i, sub in enumerate(subs if isinstance(subs, list) else []):
        if isinstance(sub, dict):
            found += ["%r in submessage %d" % (k, i) for k in sub if k not in _SUBMESSAGE_KEYS]
    return ", ".join(found) or None


def _message_from_body(body: bytes) -> NLIP_Message | None:
    obj, ok = _parse_json(body)
    return _as_message(obj) if ok else None


def _reply_as_sent(guard: _Guard, status: int, rsp_body: bytes, req_body: bytes,
                   state: _State) -> NLIP_Message:
    """The reply on the message route: the handler's message for status 200 (signed by the
    session wrapper), else an error reply with the request's token and message_id when they
    can be recovered, signed here; a control message when the request was one."""
    if status == 200 and state.response is not None:
        return state.response
    agent = guard.name
    req = _Side(state.request, req_body, len(req_body))
    release, mid = req.release(), req.message_id()
    if state.refused is not None:
        code, why = state.refused
        return _finish_reply(error_message("%s refused this request: %s." % (agent, why), release, why,
                                           code=code, sender=agent, in_reply_to=mid),
                             guard, control=req.is_control(), request_meta=req.meta())
    if status == 200:  # not from a wrapped session (should not happen): pass it on if it is NLIP
        m = _message_from_body(rsp_body)
        if m is not None:
            return _finish_reply(m, guard, control=req.is_control(), request_meta=req.meta())
        code, why = "internal", "the reply is not an NLIP_Message"
    elif status == 422:  # FastAPI could not read the body as an NLIP_Message
        found = req.problems("request")
        code = "bad_request"
        why = found[0] if found else _detail_text(rsp_body)
        if why.startswith("not an NLIP_Message"):
            why = "request is " + why
    elif status == 400:  # the reference server's answer to an exception in the handler
        code, why = "internal", _detail_text(rsp_body)
    else:
        code, why = ("bad_request" if 400 <= status < 500 else "internal"), _detail_text(rsp_body)
    text = {"bad_request": "%s cannot read this request: %s." % (agent, why),
            "internal": "%s failed while handling this request: %s." % (agent, why)}[code]
    return _finish_reply(error_message(text, release, why, code=code, sender=agent, in_reply_to=mid),
                         guard, control=req.is_control(), request_meta=req.meta())


def _detail_text(body: bytes) -> str:
    obj, ok = _parse_json(body)
    if ok and isinstance(obj, dict) and "detail" in obj:
        det = obj["detail"]
        return det if isinstance(det, str) else json.dumps(det, ensure_ascii=False)[:1000]
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return text[:1000] or "no detail"


async def stall(seconds: float) -> None:
    """Sleep ``seconds`` and go on, through any cancellation. A stalled handler that does not stop
    when its deadline passes: the rebuilders' fault mode ``timeout`` (docs/message-profile.md
    section 3) uses it, so that a rebuilder that is too slow still finishes its work late, as a
    real one would. The session wrapper drops the late reply and answers ``deadline_exceeded``
    when the handler ends; the caller's own timer has fired by then."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        try:
            await asyncio.sleep(left)
        except asyncio.CancelledError:
            pass


# ---------------------------------------------------------------- the message trace

def trace_path() -> Path:
    return config.log_dir() / TRACE_FILE


def write_trace(record: dict, path: Path | None = None) -> None:
    """Append one line to the message trace (default: the trace in config.log_dir())."""
    append_jsonl(Path(path) if path is not None else trace_path(), record)


def append_jsonl(path: str | os.PathLike, record: dict) -> None:
    """Append ``record`` as one JSON line with a single write on an O_APPEND descriptor."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(record, sort_keys=True, ensure_ascii=False, default=str) + "\n").encode("utf-8")
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        n = os.write(fd, data)
        while n < len(data):  # short writes do not happen for regular files; be safe anyway
            n += os.write(fd, data[n:])
    finally:
        os.close(fd)


def trace_hook(ex: Exchange) -> None:
    """The message trace as an exchange hook: one line per exchange (see the module doc)."""
    write_trace(trace_record(ex))


def _cut(s: Any) -> str:
    if not isinstance(s, str):
        s = json.dumps(s, sort_keys=True, ensure_ascii=False, default=str)
    return s if len(s) <= _CUT else s[:_CUT]


def _token_from_raw(obj: Any) -> str | None:
    """Conversation token from a raw JSON dict that may not validate as an NLIP_Message."""
    if not isinstance(obj, dict):
        return None
    if _is_conv_token(obj.get("format"), obj.get("subformat")) and isinstance(obj.get("content"), str):
        return obj["content"]
    subs = obj.get("submessages")
    if isinstance(subs, list):
        for s in subs:
            if (isinstance(s, dict) and _is_conv_token(s.get("format"), s.get("subformat"))
                    and isinstance(s.get("content"), str)):
                return s["content"]
    return None


def _meta_from_raw(obj: Any) -> dict | None:
    """Content of the first submessage labelled ``meta`` in a raw JSON dict, if it is a dict."""
    subs = obj.get("submessages") if isinstance(obj, dict) else None
    for s in subs if isinstance(subs, list) else []:
        if (isinstance(s, dict) and isinstance(s.get("label"), str) and s["label"].lower() == META
                and isinstance(s.get("content"), dict)):
            return s["content"]
    return None


def _meta_fields(meta: Any) -> dict:
    meta = meta if isinstance(meta, dict) else {}
    out = {k: (meta.get(k) if isinstance(meta.get(k), str) else None)
           for k in ("message_id", "in_reply_to", "sender")}
    g = meta.get("group")
    out["group"] = dict(g) if isinstance(g, dict) and _group_problem(g) is None else None
    return out


_NO_SIGNATURE = {"signer": None, "verified": None}


def _signature_fields(m: Any, v: auth.Verification | None) -> dict:
    if v is None:
        return dict(_NO_SIGNATURE)
    return {"signer": v.signer, "verified": _bound_problem(m, v) is None}


def _message_summary(m: NLIP_Message, nbytes: int, v: auth.Verification | None = None) -> dict:
    err = get_part(m, ERROR)
    return dict({"messagetype": m.messagetype,
                 "text": _cut(m.content),
                 "labels": [s.label for s in m.submessages or []
                            if s.label and s.label.lower() != META],
                 "release": get_release(m),
                 "bytes": nbytes,
                 "error": err.get("code") if isinstance(err, dict) else None},
                **_meta_fields(get_meta(m)), **_signature_fields(m, v))


def _summary(obj: Any, nbytes: int) -> dict:
    """Summary of a JSON body that is not an NLIP message (read field by field)."""
    if not isinstance(obj, dict):
        return dict({"messagetype": None, "text": _cut(obj) if obj is not None else "",
                     "labels": [], "release": None, "bytes": nbytes, "error": None},
                    **_meta_fields(None), **_NO_SIGNATURE)
    subs = obj.get("submessages") if isinstance(obj.get("submessages"), list) else []
    return dict({"messagetype": obj.get("messagetype"),
                 "text": _cut(obj.get("content", "")),
                 "labels": [s.get("label") for s in subs if isinstance(s, dict) and s.get("label")
                            and str(s.get("label")).lower() != META],
                 "release": _token_from_raw(obj),
                 "bytes": nbytes,
                 "error": None},
                **_meta_fields(_meta_from_raw(obj)), **_NO_SIGNATURE)


def _parse_json(body: bytes):
    try:
        return json.loads(body.decode("utf-8")), True
    except (UnicodeDecodeError, ValueError):
        return body.decode("utf-8", "replace"), False


class _Side:
    """One side of an exchange for the trace: the parsed message when there is one, else
    the body read as JSON (or as text when it is not JSON)."""

    def __init__(self, msg: NLIP_Message | None, body: bytes, nbytes: int,
                 v: auth.Verification | None = None):
        self.msg, self.nbytes, self.v = msg, nbytes, v
        self.obj, self.is_json = (None, True) if msg is not None else _parse_json(body)

    def summary(self) -> dict:
        if self.msg is not None:
            return _message_summary(self.msg, self.nbytes, self.v)
        if not self.is_json:
            return {"text": _cut(self.obj), "bytes": self.nbytes}
        return _summary(self.obj, self.nbytes)

    def problems(self, what: str, **expect) -> list[str]:
        if self.msg is None and not self.is_json:
            return ["%s body is not JSON" % what]
        out = check_message(self.msg if self.msg is not None else self.obj, **expect)
        if self.msg is not None and self.v is not None:
            why = _bound_problem(self.msg, self.v)
            if why is not None:
                out.append("signature: %s" % why)
        return out

    def release(self) -> str | None:
        return get_release(self.msg) if self.msg is not None else _token_from_raw(self.obj)

    def meta(self) -> dict | None:
        return get_meta(self.msg) if self.msg is not None else _meta_from_raw(self.obj)

    def message_id(self) -> str | None:
        return _message_id(self.msg if self.msg is not None else self.obj)

    def is_control(self) -> bool:
        if self.msg is not None:
            return is_control(self.msg)
        mt = self.obj.get("messagetype") if isinstance(self.obj, dict) else None
        return isinstance(mt, str) and mt.lower() == CONTROL

    def full(self):
        return self.msg.to_dict() if self.msg is not None else self.obj


def trace_record(ex: Exchange) -> dict:
    """The trace line of one exchange (see the module doc for the fields)."""
    req = _Side(ex.request, ex.request_body, ex.request_bytes, ex.request_auth)
    rsp = _Side(ex.response, ex.response_body, ex.response_bytes, ex.response_auth)
    release = req.release()
    rsp_summary = rsp.summary()
    rsp_problems = rsp.problems("response", release=release, in_reply_to=req.message_id())
    if ex.status != 200:
        rsp_summary = dict(rsp_summary, status=ex.status)
        rsp_problems = ["http %d" % ex.status] + rsp_problems
    rec = {
        "ts": _dt.datetime.fromtimestamp(ex.finished, _dt.timezone.utc).isoformat(timespec="milliseconds"),
        "run_tag": config.run_tag(),
        "agent": ex.agent,
        "path": ex.path,
        "status": ex.status,
        "ms": round(ex.ms, 1),
        "release": release,
        "request": req.summary(),
        "response": rsp_summary,
        "request_problems": req.problems("request"),
        "response_problems": rsp_problems,
    }
    if os.environ.get("RQ_TRACE_FULL") == "1":
        rec["request_full"] = req.full()
        rec["response_full"] = rsp.full()
    return rec


def read_trace(path: str | os.PathLike | None = None) -> list[dict]:
    """All trace lines as dicts (default: the trace in config.log_dir()). Blank or broken lines
    are skipped; a missing file gives []."""
    p = Path(path) if path is not None else trace_path()
    if not p.exists():
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out.append(rec)
    return out


def trace_groups(path_or_records: str | os.PathLike | Iterable[dict] | None = None, *,
                 run_tag: str | None = None) -> list[dict]:
    """The groups (G-05) found in a trace, in the order of their first exchange. Each is
    ``{"id", "size", "members": [{"index", "agent", "status", "error", "message_id", "release"}],
    "complete"}``, members sorted by index. A group is complete when every index from 0 to
    size minus 1 has an exchange whose response carries the request's group, and every
    exchange of the id names the same size. The members are the exchanges the serving agents
    traced, so a request that never reached an agent is missing from its group."""
    if path_or_records is None or isinstance(path_or_records, (str, os.PathLike)):
        records = read_trace(path_or_records)
    else:
        records = list(path_or_records)
    groups: dict[str, dict] = {}
    for r in records:
        if run_tag is not None and r.get("run_tag") != run_tag:
            continue
        req, rsp = r.get("request") or {}, r.get("response") or {}
        g = req.get("group")
        if not isinstance(g, dict) or "id" not in g:
            continue
        entry = groups.setdefault(g["id"], {"id": g["id"], "size": g.get("size"), "members": [],
                                            "_sizes": set(), "_answered": set()})
        entry["_sizes"].add(g.get("size"))
        entry["members"].append({"index": g.get("index"), "agent": r.get("agent"),
                                 "status": r.get("status"), "error": rsp.get("error"),
                                 "message_id": req.get("message_id"), "release": r.get("release")})
        if rsp.get("group") == g:
            entry["_answered"].add(g.get("index"))
    out = []
    for entry in groups.values():
        size = entry["size"]
        entry["members"].sort(key=lambda m: (m["index"] if isinstance(m["index"], int) else -1))
        entry["complete"] = (isinstance(size, int) and len(entry["_sizes"]) == 1
                             and entry["_answered"] == set(range(size)))
        del entry["_sizes"], entry["_answered"]
        out.append(entry)
    return out


def summarise_trace(path_or_records: str | os.PathLike | Iterable[dict] | None = None, *,
                    run_tag: str | None = None) -> dict:
    """Counts over a trace: exchanges, requests_invalid, responses_invalid (among status 200),
    non_200, token_mismatch (status 200, response token differs from request token), and
    exchanges per agent. ``run_tag`` keeps only lines with that run tag."""
    if path_or_records is None or isinstance(path_or_records, (str, os.PathLike)):
        records = read_trace(path_or_records)
    else:
        records = list(path_or_records)
    if run_tag is not None:
        records = [r for r in records if r.get("run_tag") == run_tag]
    s = {"exchanges": 0, "requests_invalid": 0, "responses_invalid": 0, "non_200": 0,
         "token_mismatch": 0, "by_agent": {}}
    for r in records:
        s["exchanges"] += 1
        agent = r.get("agent")
        s["by_agent"][agent] = s["by_agent"].get(agent, 0) + 1
        if r.get("request_problems"):
            s["requests_invalid"] += 1
        if r.get("status") != 200:
            s["non_200"] += 1
            continue
        if r.get("response_problems"):
            s["responses_invalid"] += 1
        if (r.get("response") or {}).get("release") != r.get("release"):
            s["token_mismatch"] += 1
    return s
