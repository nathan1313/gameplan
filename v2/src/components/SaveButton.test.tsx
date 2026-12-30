/**
 * SaveButton unit tests.
 *
 * The button is disabled when !dirty and enabled when dirty.
 * saving=true shows "Saving..." and disables the button.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import '@testing-library/jest-dom/vitest';

import { SaveButton } from "./SaveButton";

describe("SaveButton", () => {
  afterEach(() => {
    // Each render leaves a button in the DOM; clear between tests
    // so the second render's getByTestId doesn't see the first.
    document.body.innerHTML = "";
  });

  it("disabled when not dirty", () => {
    render(<SaveButton dirty={false} saving={false} onSave={() => {}} />);
    const btn = screen.getByTestId("save-button") as HTMLButtonElement;
    expect(btn.disabled).toBe(true);
    expect(btn.dataset.dirty).toBe("false");
  });

  it("enabled when dirty", () => {
    render(<SaveButton dirty={true} saving={false} onSave={() => {}} />);
    const btn = screen.getByTestId("save-button") as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    expect(btn.dataset.dirty).toBe("true");
  });

  it("shows Saving... and is disabled while saving", () => {
    render(<SaveButton dirty={true} saving={true} onSave={() => {}} />);
    const btn = screen.getByTestId("save-button") as HTMLButtonElement;
    expect(btn.textContent).toBe("Saving...");
    expect(btn.disabled).toBe(true);
  });

  it("fires onSave when clicked", async () => {
    const user = userEvent.setup();
    const onSave = vi.fn();
    render(<SaveButton dirty={true} saving={false} onSave={onSave} />);
    await user.click(screen.getByTestId("save-button"));
    expect(onSave).toHaveBeenCalledTimes(1);
  });
});
