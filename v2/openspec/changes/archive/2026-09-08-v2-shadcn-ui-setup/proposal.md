## Why

Sub-ticket #46 (epic #12). The v2 React app uses ad-hoc Tailwind
classes. The epic body specifies shadcn/ui + Radix as the design
system. This change sets up the shadcn/ui foundation.

## What Changes

- v2/tailwind.config.js with the standard shadcn/ui color palette.
- v2/postcss.config.js.
- v2/src/index.css updated to import the shadcn/ui globals.
- v2/components.json for the shadcn CLI.
- v2/package.json: add tailwindcss, postcss, autoprefixer,
  tailwindcss-animate, class-variance-authority, clsx,
  tailwind-merge, lucide-react.
- Smoke test: existing PlanCanvas / SaveButton / StatusPill still
  render after the setup (no visual regression).

## Capabilities

`skip_specs: true` (pure tooling/foundation change).
