/**
 * ProfilePicker unit tests.
 *
 * The picker renders a chip per selected profile (with an × button
 * to remove) and a "+ profile" dropdown for adding more. The
 * dropdown hides profiles already on the step.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import '@testing-library/jest-dom/vitest';

import { ProfilePicker } from "./ProfilePicker";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("ProfilePicker", () => {
  it("marks interactive controls with nodrag so React Flow ignores their mousedown", async () => {
    // Regression: without nodrag, mousedown on the select starts a
    // node drag; the onChange rebuilds the node mid-gesture, the
    // mouseup is lost, and the node sticks to the cursor.
    render(<ProfilePicker selected={["alpha"]} onAdd={vi.fn()} onRemove={vi.fn()} />);
    const select = await waitFor(() => screen.getByTestId("profile-picker-add"));
    expect(select).toHaveClass("nodrag");
    expect(screen.getByTestId("profile-chip-remove-alpha")).toHaveClass("nodrag");
  });

  it("fires onAdd when a profile is selected", async () => {
    const onAdd = vi.fn();
    const onRemove = vi.fn();
    render(<ProfilePicker selected={[]} onAdd={onAdd} onRemove={onRemove} />);
    const select = await waitFor(() => screen.getByTestId("profile-picker-add"));
    await waitFor(() => {
      const options = select.querySelectorAll("option");
      expect(options.length).toBeGreaterThan(1);
    });
    await userEvent.selectOptions(select, "example-coder");
    expect(onAdd).toHaveBeenCalledWith("example-coder");
  });

  it("hides profiles already in the selected list", async () => {
    const onAdd = vi.fn();
    const onRemove = vi.fn();
    render(
      <ProfilePicker
        selected={["example-coder"]}
        onAdd={onAdd}
        onRemove={onRemove}
      />,
    );
    const select = await waitFor(() => screen.getByTestId("profile-picker-add"));
    await waitFor(() => {
      const options = Array.from(select.querySelectorAll("option")).map(
        (o) => (o as HTMLOptionElement).value,
      );
      expect(options).not.toContain("example-coder");
    });
  });

  it("renders the placeholder option", async () => {
    const onAdd = vi.fn();
    const onRemove = vi.fn();
    render(<ProfilePicker selected={[]} onAdd={onAdd} onRemove={onRemove} />);
    const select = await waitFor(() => screen.getByTestId("profile-picker-add"));
    const placeholder = select.querySelector(
      'option[value=""]',
    ) as HTMLOptionElement | null;
    expect(placeholder).not.toBeNull();
    expect(placeholder?.textContent).toBe("+ profile");
  });

  it("renders a chip for each selected profile", async () => {
    const onAdd = vi.fn();
    const onRemove = vi.fn();
    render(
      <ProfilePicker
        selected={["example-coder", "example-validator"]}
        onAdd={onAdd}
        onRemove={onRemove}
      />,
    );
    await waitFor(() => {
      const chips = screen.getAllByTestId("profile-chip");
      expect(chips).toHaveLength(2);
    });
  });

  it("fires onRemove when the chip's × is clicked", async () => {
    const onAdd = vi.fn();
    const onRemove = vi.fn();
    render(
      <ProfilePicker
        selected={["example-coder"]}
        onAdd={onAdd}
        onRemove={onRemove}
      />,
    );
    const removeBtn = await waitFor(() =>
      screen.getByTestId("profile-chip-remove-example-coder"),
    );
    await userEvent.click(removeBtn);
    expect(onRemove).toHaveBeenCalledWith("example-coder");
  });
});
