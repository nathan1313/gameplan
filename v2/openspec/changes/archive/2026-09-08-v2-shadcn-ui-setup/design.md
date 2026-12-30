## Decisions

### Decision: shadcn/ui over MUI / Chakra

Per the epic body: "shadcn/ui + Radix primitives give us beautiful,
accessible components without Tailwind config drama."

### Decision: dark theme only (matches existing app)

The existing v2 app already uses `bg-slate-900` (dark). shadcn/ui
supports both light and dark via CSS variables; we'll start with
dark only to match the current aesthetic.

### Decision: install minimal subset

Just Tailwind + autoprefixer + postcss + the shadcn utilities
(cva, clsx, tailwind-merge). Not adding any actual shadcn
components yet — that comes per-component in future tickets.
