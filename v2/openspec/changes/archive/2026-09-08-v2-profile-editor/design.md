## Decisions

### Decision: stub the loader (Tauri commands deferred)

The Rust listProfiles / writeProfile commands are a future
sub-ticket. The React side ships with a hardcoded sample profile
set (mirroring the v1 gameplan defaults) so the UI is testable +
demonstrable.

### Decision: form layout = 2 textareas + save button

The v1 gameplan profile YAML has system_prompt (long markdown
text) and prompt_template (jinja-style with {{state.X}}). Two
stacked textareas is the most direct rendering.
