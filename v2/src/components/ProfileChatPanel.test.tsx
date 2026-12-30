/**
 * ProfileChatPanel tests — the send flow, session threading, and
 * the yaml-block save path. ModelPicker is stubbed (its catalog
 * loading is covered by its own tests); profilesLoader chat calls
 * are mocked at the module boundary.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import "@testing-library/jest-dom/vitest";

const profileChatMock = vi.fn();
const createProfileFromYamlMock = vi.fn();
vi.mock("../lib/profilesLoader", () => ({
  profileChat: (...args: unknown[]) => profileChatMock(...args),
  createProfileFromYaml: (...args: unknown[]) => createProfileFromYamlMock(...args),
}));

// Stub ModelPicker: a button that picks a fixed model.
vi.mock("./ModelPicker", () => ({
  ModelPicker: (props: {
    onChange: (v: { model_provider: string; model_id: string; base_url: string }) => void;
  }) => (
    <button
      type="button"
      data-testid="pick-model"
      onClick={() =>
        props.onChange({
          model_provider: "minimax-oauth",
          model_id: "MiniMax-M3",
          base_url: "",
        })
      }
    >
      pick model
    </button>
  ),
}));

import { ProfileChatPanel, extractYamlBlock } from "./ProfileChatPanel";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("extractYamlBlock", () => {
  it("extracts a ```yaml fenced block", () => {
    const text = "Here you go:\n\n```yaml\nname: foo\nmodel:\n  id: M3\n```\n\nDone.";
    expect(extractYamlBlock(text)).toBe("name: foo\nmodel:\n  id: M3");
  });

  it("accepts the ```yml alias", () => {
    expect(extractYamlBlock("```yml\nname: foo\n```")).toBe("name: foo");
  });

  it("returns null when no yaml block exists", () => {
    expect(extractYamlBlock("just prose")).toBeNull();
    expect(extractYamlBlock("```json\n{}\n```")).toBeNull();
  });
});

describe("ProfileChatPanel", () => {
  beforeEach(() => {
    profileChatMock.mockReset();
    createProfileFromYamlMock.mockReset();
  });

  it("send is disabled until a model is picked", async () => {
    render(<ProfileChatPanel />);
    expect(screen.getByTestId("chat-send")).toBeDisabled();
    await userEvent.click(screen.getByTestId("pick-model"));
    await waitFor(() => {
      expect(screen.getByTestId("chat-send")).toBeDisabled(); // still no message
    });
    await userEvent.type(screen.getByTestId("chat-input"), "hello");
    expect(screen.getByTestId("chat-send")).toBeEnabled();
  });

  it("sends the first turn without resume and threads the session id on the second", async () => {
    profileChatMock
      .mockResolvedValueOnce({ answer: "first answer", session_id: "sess-1" })
      .mockResolvedValueOnce({ answer: "second answer", session_id: "sess-1" });
    render(<ProfileChatPanel />);
    await userEvent.click(screen.getByTestId("pick-model"));

    await userEvent.type(screen.getByTestId("chat-input"), "make me a validator");
    await userEvent.click(screen.getByTestId("chat-send"));
    await waitFor(() => screen.getByText("first answer"));
    expect(profileChatMock).toHaveBeenNthCalledWith(1, {
      provider: "minimax-oauth",
      modelId: "MiniMax-M3",
      message: "make me a validator",
      sessionId: undefined,
    });

    await userEvent.type(screen.getByTestId("chat-input"), "tighter budget");
    await userEvent.click(screen.getByTestId("chat-send"));
    await waitFor(() => screen.getByText("second answer"));
    expect(profileChatMock).toHaveBeenNthCalledWith(2, {
      provider: "minimax-oauth",
      modelId: "MiniMax-M3",
      message: "tighter budget",
      sessionId: "sess-1",
    });
  });

  it("shows Save as profile under assistant replies containing a yaml block", async () => {
    const yaml = "name: chat-made\nmodel:\n  id: MiniMax-M3\n";
    profileChatMock.mockResolvedValueOnce({
      answer: `Done:\n\n\`\`\`yaml\n${yaml}\`\`\``,
      session_id: "sess-1",
    });
    createProfileFromYamlMock.mockResolvedValueOnce("chat-made");
    const onCreated = vi.fn();
    render(<ProfileChatPanel onCreated={onCreated} />);
    await userEvent.click(screen.getByTestId("pick-model"));
    await userEvent.type(screen.getByTestId("chat-input"), "write it");
    await userEvent.click(screen.getByTestId("chat-send"));

    const saveBtn = await screen.findByTestId("chat-save-profile");
    await userEvent.click(saveBtn);
    await waitFor(() => {
      expect(createProfileFromYamlMock).toHaveBeenCalledWith(yaml.trim());
    });
    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith("chat-made");
    });
    expect(await screen.findByTestId("chat-saved")).toHaveTextContent("chat-made");
  });

  it("surfaces chat errors inline", async () => {
    profileChatMock.mockRejectedValueOnce(new Error("hermes exploded"));
    render(<ProfileChatPanel />);
    await userEvent.click(screen.getByTestId("pick-model"));
    await userEvent.type(screen.getByTestId("chat-input"), "hi");
    await userEvent.click(screen.getByTestId("chat-send"));
    expect(await screen.findByTestId("chat-error")).toHaveTextContent(
      "hermes exploded",
    );
  });
});
