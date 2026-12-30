# Design: v2-tauri-profile-commands

## Context

The v1 profile YAML is operator-authored and richer than the UI's
Profile type: nested `model:` map, `parameters:`, `hermes_profile:`
(the pinned fallback_providers=[] wiring from issue #50), and
occasional inline comments. A naive "deserialize to struct,
serialize back" write would silently strip every field the struct
doesn't know — including the hermes_profile pin that keeps models
from being silently rerouted mid-run. That failure mode is
unacceptable, so the write path is a surgical document edit, not a
struct round-trip.

## Goals

- Read: nested YAML → flat Profile, all files, one command.
- Write: update two keys in the existing document, nothing else.
- One payload feeding both UI consumers (editor + picker).

## Decisions

- **serde_yaml::Value document edit for writes.** Load the file as
  a `Value`, set `system_prompt` / `prompt_template` on the top
  mapping, re-serialize. Unknown keys ride along untouched.
  (Trade-off: YAML comments are lost on write — serde_yaml drops
  them. Accepted: the two shipping profiles carry one trailing
  comment; the alternative — a hand-rolled line editor — is more
  fragile than the comment is valuable.)
- **Skip unparseable files on list** (mirrors list_open_issues's
  forgiving per-repo pattern). One malformed profile shouldn't blank
  the whole editor page.
- **write_profile refuses to create.** Creating new profiles is a
  CLI job (`gameplan profile`); the UI edits existing ones. This
  also makes traversal/typo writes fail loudly.
- **Delete profileLoader.ts rather than keep two loaders.** The
  picker's names list becomes `profilesLoader.listProfileNames()`,
  a one-line derive over the same payload. The old module's
  hardcoded 10-name fallback was already wrong (it listed profiles
  that don't exist on disk, like example-coder-k25).
- **Keep the jsdom stub fallback in profilesLoader** for tests that
  render components without mocking; in the real app the invoke now
  succeeds so the fallback is dead code there.

## Risks

- serde_yaml re-serialization reorders nothing (Mapping preserves
  insertion order) but normalizes quoting/indentation on the two
  edited files. Diff noise on first save per profile; acceptable.
