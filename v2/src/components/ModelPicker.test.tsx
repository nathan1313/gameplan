/**
 * ModelPicker fallback tests — issue #121.
 *
 * When listHermesModels() fails or returns [], the dropdown-based
 * Provider/Model selects can't populate and the operator is stuck.
 * The fix: render text inputs instead, with a yellow warning.
 */

import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import "@testing-library/jest-dom/vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { cleanup, fireEvent } from "@testing-library/react";

import { ModelPicker } from "./ModelPicker";

vi.mock("../lib/profilesLoader", () => ({
  listHermesModels: vi.fn(),
}));

import { listHermesModels } from "../lib/profilesLoader";
const listMock = vi.mocked(listHermesModels);

const baseValue = {
  model_provider: "",
  model_id: "",
  base_url: "",
};

beforeEach(() => {
  listMock.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("ModelPicker — issue #121 fallback", () => {
  it("renders text inputs when listHermesModels rejects", async () => {
    listMock.mockRejectedValue(new Error("invoke failed"));
    const onChange = vi.fn();
    const onBaseUrlChange = vi.fn();
    render(
      <ModelPicker
        value={baseValue}
        onChange={onChange}
        onBaseUrlChange={onBaseUrlChange}
        baseUrlManuallyEdited={false}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("model-picker-error")).toBeInTheDocument();
    });
    // Text inputs should render (not selects).
    expect(screen.getByTestId("provider-input")).toBeInTheDocument();
    expect(screen.getByTestId("model-input")).toBeInTheDocument();
    // And the fallback hint.
    expect(screen.getByTestId("model-picker-fallback-hint")).toHaveTextContent(
      "catalog",
    );
  });

  it("renders text inputs when listHermesModels returns []", async () => {
    listMock.mockResolvedValue([]);
    const onChange = vi.fn();
    render(
      <ModelPicker
        value={baseValue}
        onChange={onChange}
        onBaseUrlChange={vi.fn()}
        baseUrlManuallyEdited={false}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("model-picker-fallback-hint")).toBeInTheDocument();
    });
    expect(screen.getByTestId("provider-input")).toBeInTheDocument();
    expect(screen.getByTestId("model-input")).toBeInTheDocument();
  });

  it("renders selects when catalog loads successfully", async () => {
    listMock.mockResolvedValue([
      {
        id: "openai",
        name: "OpenAI",
        api: "https://api.openai.com/v1",
        env: [],
        models: [{ id: "gpt-4o-mini", name: "GPT-4o mini" }],
      },
    ]);
    render(
      <ModelPicker
        value={baseValue}
        onChange={vi.fn()}
        onBaseUrlChange={vi.fn()}
        baseUrlManuallyEdited={false}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    // No fallback hint shown when catalog is fine.
    expect(
      screen.queryByTestId("model-picker-fallback-hint"),
    ).not.toBeInTheDocument();
  });

  it("manual provider/model entry round-trips through onChange", async () => {
    listMock.mockRejectedValue(new Error("invoke failed"));
    // Each onChange appends to a flat call log; we can then verify
    // the final string was assembled by all the per-keystroke calls.
    // This is what the production ProfileEditor does: it owns state
    // and feeds the latest value back in via the value prop.
    const calls: string[] = [];
    const onChange = vi.fn((next: typeof baseValue) => {
      // Track the most recent provider/model values seen.
      calls.push(JSON.stringify(next));
    });
    render(
      <ModelPicker
        value={baseValue}
        onChange={onChange}
        onBaseUrlChange={vi.fn()}
        baseUrlManuallyEdited={false}
      />,
    );
    await waitFor(() => {
      expect(screen.getByTestId("provider-input")).toBeInTheDocument();
    });
    // Type "ollama" — fireEvent.change so all 6 chars commit in one tick.
    const providerInput = screen.getByTestId("provider-input");
    fireEvent.change(providerInput, { target: { value: "ollama" } });
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ model_provider: "ollama" }),
    );
    fireEvent.change(screen.getByTestId("model-input"), {
      target: { value: "llama3" },
    });
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ model_id: "llama3" }),
    );
  });
});
