# v3-openspec-wizard

Four-artifact wizard at /openspec/editor/:changeName. Each artifact (proposal/specs/design/tasks) has its own editor pane; the Next button is gated by openspec status artifact deps; Save calls the bridge's write_artifact command; Validate runs validate(change); Archive moves the change into archive/. Specs under a capability get a delta editor with ADDED/MODIFIED/REMOVED Requirements and WHEN/THEN scenarios.
