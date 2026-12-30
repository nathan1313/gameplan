/**
 * SecretsWarning tests — verify the banner only renders when secrets
 * are unwired, the wire button calls wireSecrets with the typed path,
 * and the banner surfaces candidate env-chain paths in the diagnostic
 * copy.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom/vitest";

const checkSecretsMock = vi.fn();
const wireSecretsMock = vi.fn();

vi.mock("../lib/settingsLoader", () => ({
  checkSecrets: (...args: unknown[]) => checkSecretsMock(...args),
  wireSecrets: (...args: unknown[]) => wireSecretsMock(...args),
  getGuiSettings: vi.fn(),
  setProjectsRoot: vi.fn(),
}));

import SecretsWarning from "../components/SecretsWarning";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("SecretsWarning", () => {
  it("does not render when checkSecrets reports wired=true", async () => {
    checkSecretsMock.mockResolvedValue({
      wired: true,
      candidates: ["~/.env.secrets (present)"],
      found_at: "/home/user/.env.secrets",
      gamehome_symlink_target: true,
    });
    const { container } = render(<SecretsWarning />);
    await waitFor(() => expect(checkSecretsMock).toHaveBeenCalled());
    expect(container.firstChild).toBeNull();
  });

  it("renders the banner when checkSecrets reports wired=false", async () => {
    checkSecretsMock.mockResolvedValue({
      wired: false,
      candidates: [
        "/home/user/.env.secrets",
        "/home/user/.gameplan/.env.secrets",
        ".env.secrets (unresolved)",
      ],
      found_at: null,
      gamehome_symlink_target: false,
    });
    render(<SecretsWarning />);
    expect(
      await screen.findByTestId("secrets-warning"),
    ).toBeInTheDocument();
    expect(screen.getByText(/No \.env\.secrets found/i)).toBeInTheDocument();
    // The candidates list surfaces every chain entry.
    expect(screen.getByText(/gameplan home/)).toBeInTheDocument();
  });

  it("calls wireSecrets with the typed path on click", async () => {
    checkSecretsMock.mockResolvedValue({
      wired: false,
      candidates: ["/home/user/.env.secrets"],
      found_at: null,
      gamehome_symlink_target: false,
    });
    wireSecretsMock.mockResolvedValue({
      wired: true,
      candidates: ["/home/user/.env.secrets (present)"],
      found_at: "/home/user/.env.secrets",
      gamehome_symlink_target: true,
    });
    const user = userEvent.setup();
    render(<SecretsWarning />);
    const input = await screen.findByTestId("secrets-warning-input");
    await user.type(input, "/home/user/.env.secrets");
    const btn = screen.getByTestId("secrets-warning-wire");
    await user.click(btn);
    await waitFor(() =>
      expect(wireSecretsMock).toHaveBeenCalledWith("/home/user/.env.secrets"),
    );
    // After wiring, the banner removes itself from the DOM.
    await waitFor(() =>
      expect(screen.queryByTestId("secrets-warning")).toBeNull(),
    );
  });

  it("surfaces an error when wireSecrets rejects", async () => {
    checkSecretsMock.mockResolvedValue({
      wired: false,
      candidates: [],
      found_at: null,
      gamehome_symlink_target: false,
    });
    wireSecretsMock.mockRejectedValue(new Error("source not found"));
    const user = userEvent.setup();
    render(<SecretsWarning />);
    const input = await screen.findByTestId("secrets-warning-input");
    await user.type(input, "/nope");
    await user.click(screen.getByTestId("secrets-warning-wire"));
    expect(
      await screen.findByTestId("secrets-warning-error"),
    ).toHaveTextContent(/source not found/);
  });
});