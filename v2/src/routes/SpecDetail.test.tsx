/**
 * SpecDetail.test.tsx -- coverage for the spec-detail route.
 *
 * Mocks the typed wrapper so we don't reach the Rust side; the
 * mock lets each test seed a custom `readSpec` resolution (or
 * rejection) without touching the file system.
 *
 * The seven required tests:
 *   1. renders_spec_md_on_mount
 *   2. tab_switch_shows_delta_md
 *   3. tab_switch_shows_tasks_md
 *   4. hides_delta_tab_when_delta_md_is_null
 *   5. hides_tasks_tab_when_tasks_md_is_null
 *   6. back_link_navigates_to_openspec
 *   7. readSpec_failure_renders_error_state
 *
 * The first three exercise the happy path; four and five pin the
 * "hide a tab when its md is null" behavior; six locks the back
 * link to /openspec; seven locks the I/O error path.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";

import type { SpecDoc } from "../lib/openspecSpec";

// ---- Mocks ----------------------------------------------------------------

const readSpecMock = vi.fn();
vi.mock("../lib/openspecSpec", async () => {
  // Re-export the SpecDoc type so the test file can keep using it
  // for typed mock resolutions without dragging in the Tauri runtime.
  const actual =
    await vi.importActual<typeof import("../lib/openspecSpec")>(
      "../lib/openspecSpec",
    );
  return {
    ...actual,
    readSpec: (...args: unknown[]) => readSpecMock(...args),
  };
});

// useParams is mocked so the test controls which capability the
// route "saw" in the URL. The real `useParams` reads from the
// MemoryRouter context; mocking it here is simpler than spinning
// up nested routers per test.
vi.mock("react-router-dom", async () => {
  const actual =
    await vi.importActual<typeof import("react-router-dom")>(
      "react-router-dom",
    );
  return {
    ...actual,
    useParams: vi.fn(),
  };
});

import SpecDetail from "./SpecDetail";

// ---- Helpers --------------------------------------------------------------

function renderDetail(capability: string | undefined) {
  // useParams mock -- the test passes the capability via this hook
  // so the route doesn't need to know about MemoryRouter internals.
  vi.mocked(useParams).mockReturnValue(
    capability !== undefined ? { capability } : {},
  );
  return render(
    <MemoryRouter initialEntries={[`/openspec/spec/${capability ?? ""}`]}>
      <Routes>
        <Route
          path="/openspec/spec/:capability"
          element={<SpecDetail />}
        />
        <Route
          path="/openspec"
          element={
            <div data-testid="dashboard-stub">dashboard</div>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

const FAKE_SPEC: SpecDoc = {
  capability: "tauri-openspec-bridge",
  spec_md:
    "# tauri-openspec-bridge\n\n## Purpose\n\nBridge the Tauri UI to the vendored openspec CLI.\n",
  delta_md:
    "## Delta\n\n- ADDED `openspec_read_spec`.\n- ADDED `openspec_list_specs`.\n",
  tasks_md: "## 1. Wire\n\n- [x] 1.1 Type the wrapper.\n- [ ] 1.2 Mount the route.\n",
  exists: true,
  error: null,
};

// ---- Tests ----------------------------------------------------------------

beforeEach(() => {
  readSpecMock.mockReset();
});
afterEach(cleanup);

describe("SpecDetail route", () => {
  it("renders_spec_md_on_mount", async () => {
    readSpecMock.mockResolvedValueOnce(FAKE_SPEC);
    renderDetail("tauri-openspec-bridge");
    // Title is the capability; spec body shows spec_md by default.
    expect(
      await screen.findByTestId("spec-detail-title"),
    ).toHaveTextContent("tauri-openspec-bridge");
    const body = screen.getByTestId("spec-detail-body-spec");
    expect(body).toHaveTextContent("Bridge the Tauri UI");
    expect(body).toHaveAttribute("data-active-tab", "spec");
    // readSpec was called once with the capability from the URL.
    expect(readSpecMock).toHaveBeenCalledWith("tauri-openspec-bridge");
  });

  it("tab_switch_shows_delta_md", async () => {
    readSpecMock.mockResolvedValueOnce(FAKE_SPEC);
    const user = userEvent.setup();
    renderDetail("tauri-openspec-bridge");
    // Wait for the spec body to render (confirms the read completed
    // and the tabs are mounted).
    await screen.findByTestId("spec-detail-body-spec");
    await user.click(screen.getByTestId("spec-detail-tab-delta"));
    const deltaBody = await screen.findByTestId("spec-detail-body-delta");
    expect(deltaBody).toHaveTextContent("ADDED `openspec_read_spec`");
    expect(deltaBody).toHaveAttribute("data-active-tab", "delta");
  });

  it("tab_switch_shows_tasks_md", async () => {
    readSpecMock.mockResolvedValueOnce(FAKE_SPEC);
    const user = userEvent.setup();
    renderDetail("tauri-openspec-bridge");
    await screen.findByTestId("spec-detail-body-spec");
    await user.click(screen.getByTestId("spec-detail-tab-tasks"));
    const tasksBody = await screen.findByTestId("spec-detail-body-tasks");
    expect(tasksBody).toHaveTextContent("1.1 Type the wrapper.");
    expect(tasksBody).toHaveAttribute("data-active-tab", "tasks");
  });

  it("hides_delta_tab_when_delta_md_is_null", async () => {
    readSpecMock.mockResolvedValueOnce({
      ...FAKE_SPEC,
      delta_md: null,
    });
    renderDetail("tauri-openspec-bridge");
    await screen.findByTestId("spec-detail-body-spec");
    expect(screen.queryByTestId("spec-detail-tab-delta")).toBeNull();
    // Spec tab still present.
    expect(screen.getByTestId("spec-detail-tab-spec")).toBeInTheDocument();
  });

  it("hides_tasks_tab_when_tasks_md_is_null", async () => {
    readSpecMock.mockResolvedValueOnce({
      ...FAKE_SPEC,
      tasks_md: null,
    });
    renderDetail("tauri-openspec-bridge");
    await screen.findByTestId("spec-detail-body-spec");
    expect(screen.queryByTestId("spec-detail-tab-tasks")).toBeNull();
    // Spec tab still present; delta tab also present (both sibling
    // flags are independent).
    expect(screen.getByTestId("spec-detail-tab-spec")).toBeInTheDocument();
    expect(screen.getByTestId("spec-detail-tab-delta")).toBeInTheDocument();
  });

  it("back_link_navigates_to_openspec", async () => {
    readSpecMock.mockResolvedValueOnce(FAKE_SPEC);
    renderDetail("tauri-openspec-bridge");
    const back = await screen.findByTestId("spec-detail-back-link");
    expect(back).toHaveAttribute("href", "/openspec");
  });

  it("readSpec_failure_renders_error_state", async () => {
    // Two sub-scenarios in one test: the Rust side can report an
    // error via the SpecDoc shape (`error: Some(...)`), OR the IPC
    // call itself can reject. Both paths land on the same red
    // banner; the first one is what read failures look like (e.g.
    // permission denied), the second is what transport failures
    // look like (e.g. IPC blew up). They're tested sequentially
    // because the route's behavior is identical.
    readSpecMock.mockResolvedValueOnce({
      ...FAKE_SPEC,
      spec_md: "",
      error: "permission denied: /repo/openspec/specs/widget/spec.md",
    });
    renderDetail("tauri-openspec-bridge");
    const err = await screen.findByTestId("spec-detail-error");
    expect(err).toHaveTextContent("permission denied");
  });

  it("readSpec_rejection_renders_error_state", async () => {
    // Transport-level failure: readSpec() itself rejects (subprocess
    // died, IPC channel closed, etc.). The route catches the
    // rejection and renders the same red banner with the reject
    // message.
    readSpecMock.mockRejectedValueOnce(new Error("ipc blew up"));
    renderDetail("widget");
    const err = await screen.findByTestId("spec-detail-error");
    expect(err).toHaveTextContent("ipc blew up");
  });
});
