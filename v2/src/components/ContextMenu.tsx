/**
 * ContextMenu — minimal right-click menu.
 *
 * Used by PlanCanvas for delete-node / delete-edge actions.
 * Position is set via fixed x/y in viewport coords. Clicking
 * outside dismisses.
 */

import { useEffect, useRef } from "react";

export interface ContextMenuItem {
  label: string;
  onSelect: () => void;
  testId?: string;
}

interface ContextMenuProps {
  x: number;
  y: number;
  items: ContextMenuItem[];
  onDismiss: () => void;
}

export function ContextMenu({ x, y, items, onDismiss }: ContextMenuProps) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    function onMouseDown(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        onDismiss();
      }
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onDismiss();
    }
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [onDismiss]);

  return (
    <div
      ref={ref}
      className="fixed z-50 min-w-[120px] rounded border border-border bg-card py-1 shadow-lg"
      style={{ left: x, top: y }}
      data-testid="context-menu"
      role="menu"
    >
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          role="menuitem"
          onClick={item.onSelect}
          data-testid={item.testId}
          className="block w-full px-3 py-1 text-left text-sm text-foreground hover:bg-secondary"
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}
