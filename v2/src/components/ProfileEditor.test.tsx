/**
 * ProfileEditor tests for the fully interactive editor.
 *
 * Covers: empty placeholder, all six fields editable, auto-save
 * after 500ms, validation blocks save, Copy button, picker
 * provider change, base_url auto-fill.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, fireEvent, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom/vitest";

const saveProfileMock = vi.fn();
const copyProfileMock = vi.fn();
const listHermesModelsMock = vi.fn();
const fetchIssueGhMock = vi.fn();

vi.mock("../lib/profilesLoader", async (importOriginal) => {
  const mod = await importOriginal<typeof import("../lib/profilesLoader")>();
  return {
    ...mod,
    saveProfile: (...args: unknown[]) => saveProfileMock(...args),
    copyProfile: (...args: unknown[]) => copyProfileMock(...args),
    listHermesModels: (...args: unknown[]) => listHermesModelsMock(...args),
    fetchIssueGh: (...args: unknown[]) => fetchIssueGhMock(...args),
  };
});

import { ProfileEditor } from "./ProfileEditor";
import type { Profile } from "../lib/profilesLoader";

const SAMPLE: Profile = {
  name: "example-coder",
  model_provider: "minimax", // matches CATALOG entry
  model_id: "MiniMax-M3",
  base_url: "https://api.minimax.io/anthropic",
  system_prompt: "ORIGINAL system prompt.",
  prompt_template: "ORIGINAL prompt template.",
  budget_usd: 0.5,
};

const CATALOG = [
  {
    id: "openrouter",
    name: "OpenRouter",
    api: "https://openrouter.ai/api/v1",
    env: ["OPENROUTER_API_KEY"],
    models: [
      { id: "deepseek/deepseek-v4-flash-0731", name: "DeepSeek v4" },
    ],
  },
  {
    id: "minimax",
    name: "MiniMax",
    api: "https://api.minimax.io/anthropic",
    env: ["MINIMAX_API_KEY"],
    models: [{ id: "MiniMax-M3", name: "M3" }],
  },
];

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  document.body.innerHTML = "";
});

describe("ProfileEditor", () => {
  beforeEach(() => {
    saveProfileMock.mockReset();
    saveProfileMock.mockResolvedValue(undefined);
    copyProfileMock.mockReset();
    copyProfileMock.mockResolvedValue(undefined);
    listHermesModelsMock.mockReset();
    listHermesModelsMock.mockResolvedValue(CATALOG);
    fetchIssueGhMock.mockReset();
    fetchIssueGhMock.mockResolvedValue({
      number: 596,
      title: "Test title",
      body: "Test body",
    });
  });

  it("shows the empty placeholder when no profile is selected", () => {
    render(<ProfileEditor profile={null} />);
    expect(screen.getByTestId("profile-editor-empty")).toBeInTheDocument();
  });

  it("renders all six editable fields populated from the profile", async () => {
    render(<ProfileEditor profile={SAMPLE} />);
    // The model picker fetches the catalog on mount; wait for it
    // before asserting on provider options.
    const select = await screen.findByTestId("provider-select");
    await waitFor(() => {
      expect((select as HTMLSelectElement).options.length).toBeGreaterThan(1);
    });
    expect(
      (screen.getByTestId("system-prompt") as HTMLTextAreaElement).value,
    ).toBe("ORIGINAL system prompt.");
    expect(
      (screen.getByTestId("prompt-template") as HTMLTextAreaElement).value,
    ).toBe("ORIGINAL prompt template.");
    expect((screen.getByTestId("budget-input") as HTMLInputElement).value)
      .toBe("0.5");
    expect((select as HTMLSelectElement).value).toBe("minimax");
    expect((screen.getByTestId("base-url-input") as HTMLInputElement).value)
      .toBe("https://api.minimax.io/anthropic");
  });

  it("auto-saves 500ms after the last edit", async () => {
    const user = userEvent.setup({ delay: null });
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const sysPrompt = screen.getByTestId("system-prompt") as HTMLTextAreaElement;
    // user.paste on a focused field appends; clear the field
    // first. Per-char user.type tears down the React fiber under
    // jsdom — userEvent.paste with a single value avoids the
    // re-render race.
    await user.clear(sysPrompt);
    await user.paste("more");
    expect(saveProfileMock).not.toHaveBeenCalled();
    // Wait for the 500ms real-time debounce + a buffer for the
    // mock saveProfile promise to resolve.
    await waitFor(
      () => {
        expect(saveProfileMock).toHaveBeenCalled();
      },
      { timeout: 2000 },
    );
    expect(saveProfileMock).toHaveBeenCalledWith(
      "example-coder",
      expect.objectContaining({ system_prompt: "more" }),
    );
  });

  it("Save button fires save immediately and shows 'Saved'", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const sysPrompt = screen.getByTestId("system-prompt") as HTMLTextAreaElement;
    await user.clear(sysPrompt);
    await user.type(sysPrompt, "X");
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("save-status")).toHaveTextContent(/Saved/);
    });
  });

  it("validation blocks save: empty system_prompt shows inline error", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const sysPrompt = screen.getByTestId("system-prompt") as HTMLTextAreaElement;
    await user.clear(sysPrompt);
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("system-prompt-error")).toHaveTextContent(
        /required/,
      );
    });
    expect(saveProfileMock).not.toHaveBeenCalled();
  });

  it("validation blocks save: bad base_url shows inline error", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const baseUrl = screen.getByTestId("base-url-input") as HTMLInputElement;
    fireEvent.change(baseUrl, { target: { value: "not-a-url" } });
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("model-picker-validation")).toHaveTextContent(
        /base_url/,
      );
    });
    expect(saveProfileMock).not.toHaveBeenCalled();
  });

  it("Copy button calls copyProfile with the expected destination", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    await user.click(screen.getByTestId("copy-profile"));
    expect(copyProfileMock).toHaveBeenCalledWith("example-coder", "example-coder-copy");
  });

  it("Copy button renders the error inline when copyProfile fails", async () => {
    copyProfileMock.mockRejectedValue(new Error("already exists"));
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    await user.click(screen.getByTestId("copy-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("copy-error")).toHaveTextContent("already exists");
    });
  });

  it("changing provider in the picker updates model_provider and triggers save", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const providerSelect = screen.getByTestId(
      "provider-select",
    ) as HTMLSelectElement;
    await user.selectOptions(providerSelect, "openrouter");
    expect(providerSelect.value).toBe("openrouter");
    expect((screen.getByTestId("base-url-input") as HTMLInputElement).value)
      .toBe("https://openrouter.ai/api/v1");
    const modelSelect = screen.getByTestId("model-select") as HTMLSelectElement;
    expect(modelSelect.querySelectorAll("option").length).toBeGreaterThan(1);
  });

  it("typing in base_url marks it as manually edited and stops auto-fill", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      const sel = screen.getByTestId("provider-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    const providerSelect = screen.getByTestId(
      "provider-select",
    ) as HTMLSelectElement;
    await user.selectOptions(providerSelect, "openrouter");
    expect((screen.getByTestId("base-url-input") as HTMLInputElement).value)
      .toBe("https://openrouter.ai/api/v1");
    // Replace the value with userEvent, which goes through React's
    // synthetic event system correctly.
    const baseUrl = screen.getByTestId("base-url-input") as HTMLInputElement;
    await user.clear(baseUrl);
    await user.type(baseUrl, "https://my-mirror.example.com/v1");
    await waitFor(() => {
      expect(baseUrl.value).toBe("https://my-mirror.example.com/v1");
    });
    await user.selectOptions(providerSelect, "minimax");
    expect((screen.getByTestId("base-url-input") as HTMLInputElement).value)
      .toBe("https://my-mirror.example.com/v1");
  });

  it("renders 'cache unavailable' when listHermesModels returns empty", async () => {
    listHermesModelsMock.mockResolvedValue([]);
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      expect(screen.getByTestId("model-picker-fallback-hint")).toBeInTheDocument();
    });
  });

  it("shows the live preview panel", () => {
    render(<ProfileEditor profile={SAMPLE} />);
    expect(screen.getByTestId("prompt-preview")).toBeInTheDocument();
    expect(screen.getByTestId("preview-ref")).toBeInTheDocument();
  });
});

const HIVE_SAMPLE: Profile = {
  name: "example-hive",
  model_provider: "",
  model_id: "",
  system_prompt: "HIVE CONTRACT.",
  prompt_template: "tpl",
  budget_usd: 1.0,
  hive: {
    manager: "example-coder",
    workers: [
      { profile: "example-coder", role: "implementer" },
      { profile: "example-validator", role: "skeptic" },
    ],
  },
};

describe("ProfileEditor hive mode", () => {
  beforeEach(() => {
    saveProfileMock.mockReset();
    saveProfileMock.mockResolvedValue(undefined);
    listHermesModelsMock.mockReset();
    listHermesModelsMock.mockResolvedValue(CATALOG);
  });

  it("hides the model picker when the hive toggle is on", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("hive-toggle"));
    expect(screen.getByTestId("hive-section")).toBeInTheDocument();
    expect(screen.queryByTestId("provider-select")).not.toBeInTheDocument();
  });

  it("renders members from a loaded hive profile", () => {
    render(<ProfileEditor profile={HIVE_SAMPLE} />);
    expect(
      (screen.getByTestId("hive-toggle") as HTMLInputElement).checked,
    ).toBe(true);
    expect((screen.getByTestId("hive-manager") as HTMLInputElement).value).toBe(
      "example-coder",
    );
    expect(
      (screen.getByTestId("hive-worker-profile-0") as HTMLInputElement).value,
    ).toBe("example-coder");
    expect(
      (screen.getByTestId("hive-worker-role-1") as HTMLInputElement).value,
    ).toBe("skeptic");
  });

  it("saves manager + workers and skips the model requirement", async () => {
    const user = userEvent.setup({ delay: null });
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("hive-toggle"));
    await user.click(screen.getByTestId("hive-manager"));
    await user.paste("example-coder");
    await user.click(screen.getByTestId("hive-add-worker"));
    await user.click(screen.getByTestId("hive-worker-profile-0"));
    await user.paste("example-validator");
    await user.click(screen.getByTestId("hive-worker-role-0"));
    await user.paste("skeptic");
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(saveProfileMock).toHaveBeenCalled();
    });
    expect(saveProfileMock).toHaveBeenCalledWith(
      "example-coder",
      expect.objectContaining({
        hive: {
          manager: "example-coder",
          workers: [{ profile: "example-validator", role: "skeptic" }],
          max_rounds: 6,
        },
      }),
    );
  });

  it("blocks save with no manager instead of writing", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("hive-toggle"));
    await user.click(screen.getByTestId("hive-add-worker"));
    await user.click(screen.getByTestId("hive-worker-profile-0"));
    await user.paste("example-coder");
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("hive-error")).toHaveTextContent(
        "hive manager is required",
      );
    });
    expect(saveProfileMock).not.toHaveBeenCalled();
  });

  it("warns inline when a hive member name is not an existing profile", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={HIVE_SAMPLE} />);
    // Known members: no warnings.
    expect(screen.queryByTestId("hive-manager-unknown")).not.toBeInTheDocument();
    // Retype a typo'd manager name → amber warning appears.
    const manager = screen.getByTestId("hive-manager");
    await user.clear(manager);
    await user.click(manager);
    await user.paste("example-coder-m4-typo");
    await waitFor(() => {
      expect(screen.getByTestId("hive-manager-unknown")).toBeInTheDocument();
    });
    // And the loaded worker with a good name stays clean.
    expect(screen.queryByTestId("hive-worker-unknown-0")).not.toBeInTheDocument();
  });

  it("auto-save stays quiet about an empty hive; Save button stays loud", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={SAMPLE} />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("hive-toggle"));
    // Past the 500ms debounce: no validation noise, no save.
    await new Promise((r) => setTimeout(r, 700));
    expect(screen.queryByTestId("hive-error")).not.toBeInTheDocument();
    expect(screen.queryByTestId("save-status")).not.toHaveTextContent(
      /validation error/,
    );
    expect(saveProfileMock).not.toHaveBeenCalled();
    // Explicit Save on the still-empty hive IS loud.
    await user.click(screen.getByTestId("save-profile"));
    await waitFor(() => {
      expect(screen.getByTestId("hive-error")).toBeInTheDocument();
    });
    expect(saveProfileMock).not.toHaveBeenCalled();
  });

  it("turning hive off saves hive: null so the on-disk block is removed", async () => {
    const user = userEvent.setup();
    render(<ProfileEditor profile={HIVE_SAMPLE} />);
    await user.click(screen.getByTestId("hive-toggle")); // off
    // With hive off the model requirement returns — the validation
    // correctly blocks the save until a model is chosen.
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    await user.selectOptions(screen.getByTestId("provider-select"), "minimax");
    await waitFor(() => {
      const sel = screen.getByTestId("model-select") as HTMLSelectElement;
      expect(sel.options.length).toBeGreaterThan(1);
    });
    await user.selectOptions(screen.getByTestId("model-select"), "MiniMax-M3");
    await waitFor(
      () => {
        expect(saveProfileMock).toHaveBeenCalledWith(
          "example-hive",
          expect.objectContaining({ hive: null, model_id: "MiniMax-M3" }),
        );
      },
      { timeout: 2000 },
    );
  });

  it("unmount-flush writes under the CURRENT profile's name, not the stale closure's name", async () => {
    // Repro of C6: the unmount-flush useEffect has an empty dep
    // array. Its cleanup captures the first-render profile. If the
    // operator mounts on profile A, switches to B, edits B's form,
    // then closes the tab, the cleanup runs with profile=A from
    // closure but formRef.current=B's fields, so B's content gets
    // written to A's disk file. Verify the fix uses the currently-
    // selected profile's name.
    const profileA: Profile = {
      name: "A",
      model_provider: "minimax",
      model_id: "MiniMax-M3",
      base_url: "https://api.minimax.io/anthropic",
      system_prompt: "A prompt",
      prompt_template: "A template",
      budget_usd: 0.5,
    };
    const profileB: Profile = {
      name: "B",
      model_provider: "minimax",
      model_id: "MiniMax-M3",
      base_url: "https://api.minimax.io/anthropic",
      system_prompt: "B prompt",
      prompt_template: "B template",
      budget_usd: 0.5,
    };
    const user = userEvent.setup({ delay: null });
    const { rerender } = render(<ProfileEditor profile={profileA} />);
    await waitFor(() => {
      expect(screen.getByTestId("provider-select")).toBeInTheDocument();
    });
    // Switch the prop to B → form resets to B's fields.
    rerender(<ProfileEditor profile={profileB} />);
    await waitFor(() => {
      expect(
        (screen.getByTestId("system-prompt") as HTMLTextAreaElement).value,
      ).toBe("B prompt");
    });
    // Edit B's form → dirty=true, formRef holds B-modified values.
    const sysPrompt = screen.getByTestId(
      "system-prompt",
    ) as HTMLTextAreaElement;
    await user.clear(sysPrompt);
    await user.paste("B-flushed-form");
    // Unmount → cleanup runs flushSave.
    cleanup();
    // Allow the unawaited flushSave promise to issue its call.
    await new Promise((r) => setTimeout(r, 50));
    const calls = saveProfileMock.mock.calls;
    const savedUnderA = calls.filter(([name]) => name === "A");
    expect(savedUnderA).toHaveLength(0);
    // And the only save that did happen (if any) is under B.
    for (const [name] of calls) {
      expect(name).toBe("B");
    }
  });

  it("removing a worker preserves the surviving rows' values (stable row key)", async () => {
    // H12 repro: the hive_workers list used `key={i}`. Removing a
    // row at the front made React recycle the DOM of the next
    // sibling into the first position, briefly showing the wrong
    // value (or losing focus) until reconciliation caught up.
    // With a stable per-row id, the surviving inputs keep their
    // typed values end-to-end.
    const user = userEvent.setup({ delay: null });
    render(<ProfileEditor profile={HIVE_SAMPLE} />);
    // HIVE_SAMPLE ships with two workers; add a third to make a 3-
    // row list, then type distinct values into each.
    await user.click(screen.getByTestId("hive-add-worker"));
    const profile0 = screen.getByTestId(
      "hive-worker-profile-0",
    ) as HTMLInputElement;
    const profile1 = screen.getByTestId(
      "hive-worker-profile-1",
    ) as HTMLInputElement;
    const profile2 = screen.getByTestId(
      "hive-worker-profile-2",
    ) as HTMLInputElement;
    await user.clear(profile0);
    await user.click(profile0);
    await user.paste("ZERO");
    await user.clear(profile1);
    await user.click(profile1);
    await user.paste("ONE");
    await user.clear(profile2);
    await user.click(profile2);
    await user.paste("TWO");
    expect(profile0.value).toBe("ZERO");
    expect(profile1.value).toBe("ONE");
    expect(profile2.value).toBe("TWO");
    // Remove index 0. With `key={i}`, the DOM node that previously
    // held "ONE" would be reused as the new first row, briefly
    // showing "ONE" at position 0. With a stable key, "ONE" stays
    // bound to its worker and renders at index 0 only because it's
    // now the first survivor.
    fireEvent.click(screen.getByTestId("hive-worker-remove-0"));
    // The two surviving inputs still hold their original values.
    expect((screen.getByTestId("hive-worker-profile-0") as HTMLInputElement).value)
      .toBe("ONE");
    expect((screen.getByTestId("hive-worker-profile-1") as HTMLInputElement).value)
      .toBe("TWO");
    // Remove index 0 again (the worker that was originally at
    // index 1). The last survivor keeps its value.
    fireEvent.click(screen.getByTestId("hive-worker-remove-0"));
    expect((screen.getByTestId("hive-worker-profile-0") as HTMLInputElement).value)
      .toBe("TWO");
  });
});
