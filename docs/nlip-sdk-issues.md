# Reference SDK defects: reproductions for upstream

This file lists the defects of the reference SDK named under G-09 and G-10 in `docs/nlip-gaps.md`, one entry each, written so that it can be sent to the maintainers as it stands. Nothing has been filed or sent. Each reproduction is a complete script. It was run on 29 November 2026 with Python 3.14.7, `nlip_sdk` 0.1.3, `nlip_server` 0.1.3, FastAPI 0.165.0 and Starlette 1.10.0, and the output shown is what it printed (tracebacks cut to their last frame). Line numbers refer to the installed 0.1.3 sources. `verification/tests/test_sdk_facts.py` pins entries 1, 2, 3, 5 and 6, so a release that fixes them will show up there as failing tests; entry 4 is recorded in decisions D-005 and has no test.

Our code does not depend on any of these being fixed. `src/common/nlip_io.py` works around each of them (see the G entries).

## 1. `find_labeled_submessage` raises on a message without submessages (G-09)

`NLIP_Message.find_labeled_submessage` (`nlip_sdk/nlip.py:273`) loops over `self.submessages`, which is `None` until a submessage is added.

```python
from nlip_sdk.nlip import NLIP_Factory

msg = NLIP_Factory.create_text("hello")   # no submessages
print(msg.submessages)
print(msg.find_labeled_submessage("task"))
```

Output:

```
None
TypeError: 'NoneType' object is not iterable
```

Expected: `None`, as for a message whose submessages have no matching label. Suggested fix: `for submsg in self.submessages or []:`.

## 2. `add_token` passes `label` as `force_change` for a conversation token (G-09)

`add_token(token, token_type, label)` calls `self.add_conversation_token(token, label)` (`nlip_sdk/nlip.py:309`). The second positional parameter of `add_conversation_token` is `force_change`, so the label is never stored, and a non-empty label turns on `force_change`: a second call replaces the existing token instead of leaving it.

```python
from nlip_sdk.nlip import NLIP_Factory

msg = NLIP_Factory.create_text("hello")
msg.add_token("rel-1", "conversation", label="release")
print(msg.submessages[0].label)

msg.add_token("rel-2", "conversation", label="release")
print(msg.extract_conversation_token())
```

Output:

```
None
rel-2
```

Expected: `release`, and `rel-1` (without `force_change`, `add_conversation_token` keeps an existing token). Suggested fix: `return self.add_conversation_token(token, label=label)`. The `authorization` branch is not affected: the second parameter of `add_authentication_token` is `label`.

## 3. `add_token` with a non-reserved type always raises (G-09)

For a token type that is neither `authorization` nor `conversation`, `add_token` ends with `return self.add_submessage(self, submsg)` (`nlip_sdk/nlip.py:315`), which passes the message twice.

```python
from nlip_sdk.nlip import NLIP_Factory

msg = NLIP_Factory.create_text("hello")
msg.add_token("abc", "session")
```

Output:

```
TypeError: NLIP_Message.add_submessage() takes 2 positional arguments but 3 were given
```

Expected: a `token` submessage with subformat `session` and content `abc`. Suggested fix: `return self.add_submessage(submsg)`.

## 4. `add_conversation_token(..., force_change=True)` raises on a top-level token (G-09)

`extract_conversation_token` finds a token on the top-level message as well as in submessages, but the `force_change` branch of `add_conversation_token` (`nlip_sdk/nlip.py:177`) only loops over `self.submessages`. On a message whose only token is the top-level one, and which has no submessages, that loop raises. With submessages present, the top-level token is left unchanged.

```python
from nlip_sdk.nlip import NLIP_Factory

msg = NLIP_Factory.create_token("rel-1", "conversation")   # a top-level token, no submessages
print(msg.extract_conversation_token())
msg.add_conversation_token("rel-2", force_change=True)
```

Output:

```
rel-1
TypeError: 'NoneType' object is not iterable
```

Expected: the token becomes `rel-2`. The reference server reaches this path itself: `NLIP_Session.correlated_execute` calls `rsp.add_conversation_token(other_correlator, True)` on every response to a request that carried a token, so a handler that returns a top-level token message gets HTTP 400. Suggested fix: update the top-level content when the top-level message is the token, and loop over `self.submessages or []`. The loop also matches the subformat by prefix (`ReservedTokens.is_conv`) while `extract_conversation_token` matches it exactly; one rule for both would be clearer.

## 5. `POST /nlip` answers 307 instead of serving the message (G-10)

`setup_server` mounts the message router with `prefix="/nlip"` (`nlip_server/server.py:147`) and the route is `@router.post("/")` (`nlip_server/routes/nlip.py:56`), so the only message path is `/nlip/`. A POST to `/nlip` gets Starlette's slash redirect. Many HTTP clients do not repeat a POST body after a 307.

```python
from fastapi.testclient import TestClient
from nlip_sdk.nlip import NLIP_Factory
from nlip_server.server import NLIP_Session, SafeApplication, setup_server


class Echo(NLIP_Session):
    async def execute(self, msg):
        return msg


class App(SafeApplication):
    def create_session(self):
        return Echo()


with TestClient(setup_server(App())) as c:
    body = NLIP_Factory.create_text("hi").to_dict()
    r = c.post("/nlip", json=body, follow_redirects=False)
    print(r.status_code, r.headers.get("location"))
    r = c.post("/nlip/", json=body)
    print(r.status_code, r.text)
```

Output:

```
307 http://testserver/nlip/
200 {"messagetype":null,"format":"text","subformat":"english","content":"hi","label":null,"submessages":null}
```

Expected: `200` on `/nlip` as on `/nlip/`. Suggested fix: register the endpoint for both paths, `@router.post("")` next to `@router.post("/")`. A copy of the route with both decorators, mounted with the same prefix, answered 200 on both paths with FastAPI 0.165.0.

## 6. Responses are serialised with null fields (G-10)

The second line of the output of entry 5 shows it: the response carries `"messagetype": null`, `"label": null` and `"submessages": null`, although `NLIP_Message.to_json()` and `to_dict()` omit `None` fields. The route returns the `NLIP_Message` without `response_model_exclude_none`, so FastAPI writes every field. A client that compares a reply with `to_dict()` of the same message finds a difference where there is none.

Expected: the same JSON as `msg.to_json()`. Suggested fix: `@router.post("/", response_model=nlip.NLIP_Message, response_model_exclude_none=True)`; the same copy of the route as in entry 5, with these arguments, answered `{"format":"text","subformat":"english","content":"hi"}`.
