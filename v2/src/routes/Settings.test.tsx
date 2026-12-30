/**
 * /settings page tests.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom/vitest";

const getGuiSettingsMock = vi.fn();
const setProjectsRootMock = vi.fn();
const setDefaultModelMock = vi.fn();
const setThemeMock = vi.fn();
vi.mock("../lib/settingsLoader", () => ({
  getGuiSettings: (...args: unknown[]) => getGuiSettingsMock(...args),
  setProjectsRoot: (...args: unknown[]) => setProjectsRootMock(...args),
  setDefaultModel: (...args: unknown[]) => setDefaultModelMock(...args),
  setTheme: (...args: unknown[]) => setThemeMock(...args),
  // SecretsWarning (which now wraps every route via App.tsx + TauriBanner)
  // calls these. Default mocks resolve to a "secrets wired, OK" state so
  // the banner stays hidden in tests.
  checkSecrets: () => Promise.resolve({ wired: true, env_chain: [] }),
  wireSecrets: () => Promise.resolve({ wired: true, env_chain: [] }),
}));

const listHermesModelsMock = vi.fn();
vi.mock("../lib/profilesLoader", () => ({
  listHermesModels: (...args: unknown[]) => listHermesModelsMock(...args),
}));

import Settings from "./Settings";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  // #140: reset the html class so tests don't leak the theme.
  document.documentElement.classList.remove("dark", "light");
});

describe("/settings page", () => {
  beforeEach(() => {
    getGuiSettingsMock.mockResolvedValue({ projects_root: "/home/user/projects" });
    setProjectsRootMock.mockResolvedValue({ projects_root: "/home/user/projects" });
    setDefaultModelMock.mockResolvedValue({});
    listHermesModelsMock.mockResolvedValue([
      { id: "openai", name: "OpenAI", models: [{ id: "gpt-4o-mini", name: "GPT-4o mini" }] },
      { id: "anthropic", name: "Anthropic", models: [{ id: "claude-3-5-sonnet-20240620", name: "Claude 3.5 Sonnet" }] },
    ]);
  });

  it("loads the current projects root", async () => {
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("projects-root-input")).toHaveValue(
        "/home/user/projects",
      );
    });
  });

  it("saves an edited root", async () => {
    const user = userEvent.setup();
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("projects-root-input")).toHaveValue(
        "/home/user/projects",
      );
    });
    const input = screen.getByTestId("projects-root-input");
    await user.clear(input);
    await user.paste("/home/user/projects");
    setProjectsRootMock.mockResolvedValue({ projects_root: "/home/user/projects" });
    await user.click(screen.getByTestId("settings-save"));
    await waitFor(() => {
      expect(screen.getByTestId("settings-saved")).toBeInTheDocument();
    });
    expect(setProjectsRootMock).toHaveBeenCalledWith("/home/user/projects");
  });

  it("surfaces save errors inline", async () => {
    getGuiSettingsMock.mockResolvedValue({});
    setProjectsRootMock.mockRejectedValue(new Error("must be absolute"));
    const user = userEvent.setup();
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("projects-root-input")).toBeEnabled();
    });
    await user.click(screen.getByTestId("projects-root-input"));
    await user.paste("relative/path");
    await user.click(screen.getByTestId("settings-save"));
    await waitFor(() => {
      expect(screen.getByTestId("settings-error")).toHaveTextContent(
        "must be absolute",
      );
    });
  });

  // #123 — default model picker
  it("loads the saved default model and offers it in the provider dropdown", async () => {
    getGuiSettingsMock.mockResolvedValue({
      default_model_provider: "anthropic",
      default_model_id: "claude-3-5-sonnet-20240620",
    });
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-default-provider")).toHaveValue("anthropic");
    });
    expect(screen.getByTestId("settings-default-model-id")).toHaveValue(
      "claude-3-5-sonnet-20240620",
    );
  });

  it("saves the picked provider/model via set_default_model", async () => {
    const user = userEvent.setup();
    render(<Settings />);
    // Wait for the catalog to load so the dropdown is populated.
    await waitFor(() => {
      expect(
        screen.getByRole("option", { name: /OpenAI/ }),
      ).toBeInTheDocument();
    });
    // Change provider to openai.
    await user.selectOptions(
      screen.getByTestId("settings-default-provider"),
      "openai",
    );
    // Model id should reset to "" so the operator picks fresh.
    expect(screen.getByTestId("settings-default-model-id")).toHaveValue("");
    // Pick gpt-4o-mini.
    await user.selectOptions(
      screen.getByTestId("settings-default-model-id"),
      "gpt-4o-mini",
    );
    await user.click(screen.getByTestId("settings-save-default-model"));
    await waitFor(() => {
      expect(screen.getByTestId("settings-saved")).toBeInTheDocument();
    });
    expect(setDefaultModelMock).toHaveBeenCalledWith("openai", "gpt-4o-mini");
  });

  // #141: keyboard shortcuts reference card on Settings.
  it("renders the keyboard shortcuts section with the ⌘K row", async () => {
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-shortcuts")).toBeInTheDocument();
    });
    expect(screen.getByTestId("shortcut-cmd-k")).toHaveTextContent("⌘ K");
    // Esc + arrow keys are listed too.
    expect(screen.getByText(/Esc/)).toBeInTheDocument();
    expect(screen.getByText(/↑ \/ ↓/)).toBeInTheDocument();
  });

  it("Clear button resets provider + model and lets the next save persist empty strings", async () => {
    const user = userEvent.setup();
    getGuiSettingsMock.mockResolvedValue({
      default_model_provider: "anthropic",
      default_model_id: "claude-3-5-sonnet-20240620",
    });
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-default-provider")).toHaveValue("anthropic");
    });
    await user.click(screen.getByTestId("settings-clear-default-model"));
    expect(screen.getByTestId("settings-default-provider")).toHaveValue("");
    expect(screen.getByTestId("settings-default-model-id")).toHaveValue("");
    await user.click(screen.getByTestId("settings-save-default-model"));
    expect(setDefaultModelMock).toHaveBeenCalledWith("", "");
  });

  // #140: theme picker. Three options; clicking one persists via
  // `setTheme` and flips the class on <html>. Default is "dark".
  it("renders three theme buttons with dark active by default", async () => {
    getGuiSettingsMock.mockResolvedValue({});
    listHermesModelsMock.mockResolvedValue([]);
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-theme-dark")).toBeInTheDocument();
    });
    expect(screen.getByTestId("settings-theme-dark")).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(screen.getByTestId("settings-theme-light")).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(screen.getByTestId("settings-theme-system")).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  it("persists the picked theme and flips the <html> class", async () => {
    const user = userEvent.setup();
    getGuiSettingsMock.mockResolvedValue({ theme: "dark" });
    listHermesModelsMock.mockResolvedValue([]);
    setThemeMock.mockResolvedValue({ theme: "light" });
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-theme-light")).toBeInTheDocument();
    });
    await user.click(screen.getByTestId("settings-theme-light"));
    await waitFor(() => {
      expect(setThemeMock).toHaveBeenCalledWith("light");
    });
    expect(document.documentElement.classList.contains("light")).toBe(true);
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("restores the persisted theme on mount", async () => {
    getGuiSettingsMock.mockResolvedValue({ theme: "system" });
    listHermesModelsMock.mockResolvedValue([]);
    render(<Settings />);
    await waitFor(() => {
      expect(screen.getByTestId("settings-theme-system")).toHaveAttribute(
        "aria-checked",
        "true",
      );
    });
  });
});
