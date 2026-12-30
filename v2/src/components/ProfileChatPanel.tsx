/**
 * ProfileChatPanel — chat with a model to author a new profile.
 *
 * The operator picks the chat model (ModelPicker on top), describes
 * the profile they want, and iterates. The Rust side runs
 * `hermes chat -Q` with a generator system prompt on turn one and
 * `--resume <session_id>` after, so the model keeps context.
 *
 * When an assistant reply contains a ```yaml fenced block, a
 * "Save as profile" button appears under that message; clicking it
 * calls create_profile_from_yaml and notifies the parent so the
 * profile list refreshes and the new profile opens in the editor.
 */

import { useEffect, useRef, useState } from "react";

import { ModelPicker, type ModelPickerValue } from "./ModelPicker";
import { createProfileFromYaml, profileChat } from "../lib/profilesLoader";

interface ChatMessage {
  role: "user" | "assistant";
  text: string;
}

interface ProfileChatPanelProps {
  /** Called with the new profile's name after a successful save. */
  onCreated?: (name: string) => void;
}

/** Extract the first ```yaml fenced block from a chat answer. */
export function extractYamlBlock(text: string): string | null {
  const m = /```ya?ml\s*\n([\s\S]*?)```/.exec(text);
  return m ? m[1].trim() : null;
}

export function ProfileChatPanel({ onCreated }: ProfileChatPanelProps) {
  const [model, setModel] = useState<ModelPickerValue>({
    model_provider: "",
    model_id: "",
    base_url: "",
  });
  const [baseUrlManuallyEdited, setBaseUrlManuallyEdited] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedName, setSavedName] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  // Tracks the latest RAF id so we can cancel it on unmount.
  const scrollRafRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (scrollRafRef.current !== null) {
        cancelAnimationFrame(scrollRafRef.current);
      }
    };
  }, []);

  const modelReady = model.model_provider !== "" && model.model_id !== "";

  async function handleSend() {
    const text = input.trim();
    if (!text || sending || !modelReady) return;
    setSending(true);
    setError(null);
    setMessages((prev) => [...prev, { role: "user", text }]);
    setInput("");
    try {
      const turn = await profileChat({
        provider: model.model_provider,
        modelId: model.model_id,
        message: text,
        sessionId: sessionId ?? undefined,
      });
      if (turn.session_id) setSessionId(turn.session_id);
      setMessages((prev) => [...prev, { role: "assistant", text: turn.answer }]);
      // Scroll the transcript to the bottom on the next frame. Use
      // scrollTop = scrollHeight (universal across scrollable
      // containers) and gate by view presence — fires after DOM
      // updates. Safe under jsdom (no scrollTo method).
      const apply = () => {
        scrollRafRef.current = null;
        const el = listRef.current;
        if (el) el.scrollTop = el.scrollHeight;
      };
      scrollRafRef.current = requestAnimationFrame(apply);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  }

  async function handleSaveYaml(yaml: string) {
    setError(null);
    try {
      const name = await createProfileFromYaml(yaml);
      setSavedName(name);
      onCreated?.(name);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  function handleReset() {
    setMessages([]);
    setSessionId(null);
    setSavedName(null);
    setError(null);
  }

  return (
    <div className="flex flex-col space-y-3" data-testid="profile-chat">
      <div className="flex items-end justify-between gap-3">
        <div className="flex-1">
          <ModelPicker
            value={model}
            onChange={setModel}
            onBaseUrlChange={(v) => {
              setModel((m) => ({ ...m, base_url: v }));
              setBaseUrlManuallyEdited(true);
            }}
            baseUrlManuallyEdited={baseUrlManuallyEdited}
          />
        </div>
        <button
          type="button"
          className="rounded border border-border bg-background px-3 py-1 text-sm text-foreground hover:bg-secondary disabled:opacity-50"
          onClick={handleReset}
          disabled={messages.length === 0}
          data-testid="chat-reset"
        >
          New chat
        </button>
      </div>

      <div
        ref={listRef}
        className="h-96 space-y-2 overflow-y-auto rounded border border-border bg-background p-3"
        data-testid="chat-transcript"
      >
        {messages.length === 0 ? (
          <p className="text-sm text-muted-foreground" data-testid="chat-empty">
            {modelReady
              ? "Describe the profile you want — e.g. “a strict validator for iOS UI-test fixes, cheap model, rejects empty diffs.”"
              : "Pick a model above to start."}
          </p>
        ) : (
          messages.map((m, i) => (
            <div
              key={i}
              className={
                m.role === "user"
                  ? "ml-8 rounded bg-blue-900/40 p-2"
                  : "mr-8 rounded bg-card p-2"
              }
              data-testid={`chat-${m.role}`}
            >
              <p className="whitespace-pre-wrap text-sm text-foreground">{m.text}</p>
              {m.role === "assistant" && extractYamlBlock(m.text) ? (
                <button
                  type="button"
                  className="mt-2 rounded bg-green-700 px-2 py-1 text-xs font-semibold text-white hover:bg-green-600"
                  onClick={() => handleSaveYaml(extractYamlBlock(m.text)!)}
                  data-testid="chat-save-profile"
                >
                  Save as profile
                </button>
              ) : null}
            </div>
          ))
        )}
        {sending ? (
          <p className="text-sm text-muted-foreground" data-testid="chat-thinking">
            …
          </p>
        ) : null}
      </div>

      {error ? (
        <p
          className="rounded border border-red-700 bg-red-900/30 p-2 text-xs text-red-300"
          data-testid="chat-error"
        >
          {error}
        </p>
      ) : null}
      {savedName ? (
        <p className="text-xs text-green-400" data-testid="chat-saved">
          Saved profile <span className="font-mono">{savedName}</span> — it is
          selected in the editor now.
        </p>
      ) : null}

      <div className="flex gap-2">
        <textarea
          className="flex-1 rounded border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-50"
          rows={2}
          placeholder={modelReady ? "Message…" : "Pick a model first"}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              handleSend();
            }
          }}
          disabled={!modelReady || sending}
          data-testid="chat-input"
        />
        <button
          type="button"
          className="rounded bg-blue-600 px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:bg-secondary"
          onClick={handleSend}
          disabled={!modelReady || sending || input.trim() === ""}
          data-testid="chat-send"
        >
          Send
        </button>
      </div>
    </div>
  );
}
