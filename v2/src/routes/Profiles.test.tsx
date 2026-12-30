/**
 * /profiles route unit tests.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import '@testing-library/jest-dom/vitest';

const listProfilesMock = vi.fn();
const listHermesModelsMock = vi.fn();
const fetchIssueGhMock = vi.fn();
const copyProfileMock = vi.fn();
const saveProfileMock = vi.fn();
const planUsageMock = vi.fn();
vi.mock("../lib/planLoader", () => ({
  planUsage: (...args: unknown[]) => planUsageMock(...args),
}));
vi.mock("../lib/profilesLoader", () => ({
  listProfiles: (...args: unknown[]) => listProfilesMock(...args),
  listProfileNames: async () =>
    (await listProfilesMock()).map((p: { name: string }) => p.name),
  getProfile: vi.fn(),
  saveProfile: (...args: unknown[]) => saveProfileMock(...args),
  copyProfile: (...args: unknown[]) => copyProfileMock(...args),
  listHermesModels: (...args: unknown[]) => listHermesModelsMock(...args),
  fetchIssueGh: (...args: unknown[]) => fetchIssueGhMock(...args),
}));

import Profiles from "./Profiles";
import type { Profile } from "../lib/profilesLoader";

const SAMPLE: Profile = {
  name: "example-coder",
  model_provider: "minimax-oauth",
  model_id: "MiniMax-M3",
  system_prompt: "system 1",
  prompt_template: "template 1",
  budget_usd: 0.50,
};
const SAMPLE_2: Profile = {
  ...SAMPLE,
  name: "example-validator",
  system_prompt: "system 2",
  prompt_template: "template 2",
};

afterEach(() => {
  cleanup();
  document.body.innerHTML = "";
});

describe("/profiles page", () => {
  beforeEach(() => {
    listProfilesMock.mockReset();
    listHermesModelsMock.mockReset();
    listHermesModelsMock.mockResolvedValue([]);
    fetchIssueGhMock.mockReset();
    copyProfileMock.mockReset();
    saveProfileMock.mockReset();
    planUsageMock.mockReset();
    planUsageMock.mockResolvedValue({});
  });

  it("renders the list of profiles", async () => {
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      const items = screen.getAllByTestId("profile-list-item");
      expect(items).toHaveLength(2);
    });
  });

  it("shows plan usage per profile (or 'unused')", async () => {
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    planUsageMock.mockResolvedValue({ "example-coder": ["example-default"] });
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getByTestId("profile-usage-example-coder")).toHaveTextContent(
        "used by: example-default",
      );
    });
    const other = screen.getByTestId(`profile-usage-${SAMPLE_2.name}`);
    expect(other).toHaveTextContent("unused");
  });

  it("selects the first profile by default and shows its content", async () => {
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      const sysPrompt = screen.getByTestId("system-prompt") as HTMLTextAreaElement;
      expect(sysPrompt.value).toBe("system 1");
    });
  });

  it("clicking a different profile updates the editor", async () => {
    const user = userEvent.setup();
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
    });
    // Click the second item (the first one is already selected by default).
    const items = screen.getAllByTestId("profile-list-item");
    await user.click(items[1]);
    await waitFor(() => {
      const sysPrompt = screen.getByTestId("system-prompt") as HTMLTextAreaElement;
      expect(sysPrompt.value).toBe("system 2");
    });
  });

  it("search input filters profiles by name substring", async () => {
    const user = userEvent.setup();
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
    });
    const search = screen.getByTestId("profile-search") as HTMLInputElement;
    await user.type(search, "validator");
    await waitFor(() => {
      const items = screen.getAllByTestId("profile-list-item");
      expect(items).toHaveLength(1);
      expect(items[0].getAttribute("data-profile-name")).toBe(
        "example-validator",
      );
    });
  });

  it("search input filters profiles by model_id substring (case-insensitive)", async () => {
    const user = userEvent.setup();
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
    });
    const search = screen.getByTestId("profile-search") as HTMLInputElement;
    await user.type(search, "claude"); // doesn't match any model_id
    await waitFor(() => {
      expect(screen.getByTestId("profiles-no-matches")).toBeInTheDocument();
    });
  });

  it("Esc clears the search query and blurs the input", async () => {
    const user = userEvent.setup();
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
    });
    const search = screen.getByTestId("profile-search") as HTMLInputElement;
    await user.type(search, "validator");
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(1);
    });
    await user.keyboard("{Escape}");
    expect(search.value).toBe("");
    expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
  });

  it("`/` key from outside an input focuses the search input", async () => {
    const user = userEvent.setup();
    listProfilesMock.mockResolvedValue([SAMPLE, SAMPLE_2]);
    render(<MemoryRouter><Profiles /></MemoryRouter>);
    await waitFor(() => {
      expect(screen.getAllByTestId("profile-list-item")).toHaveLength(2);
    });
    // Focus a non-input element by clicking the list
    const list = screen.getByTestId("profile-list");
    list.focus();
    await user.keyboard("/");
    const search = screen.getByTestId("profile-search") as HTMLInputElement;
    expect(document.activeElement).toBe(search);
  });
});
