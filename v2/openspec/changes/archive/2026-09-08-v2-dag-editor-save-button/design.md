## Decisions

### Decision: deep-equal for dirty detection

JSON.stringify equality is sufficient for v1 (Plan is a JSON-shaped
object with primitives, arrays, and nested objects — no Maps or
Sets). A structuredClone + structural compare is the more robust
option but JSON is fine for the v2 shape.

### Decision: Save in the parent (Editor)

The Save logic lives in Editor.tsx, not in PlanCanvas. The
canvas is a controlled component for rendering; the parent owns
the Plan state and decides what to do with it.
