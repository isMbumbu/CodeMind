"use client";

import { FormEvent, KeyboardEvent, useEffect, useRef } from "react";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled: boolean;
  pending: boolean;
  placeholder: string;
}

const MAX_HEIGHT_PX = 200;

export function Composer({ value, onChange, onSubmit, disabled, pending, placeholder }: Props) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const canSend = !disabled && !pending && value.trim().length > 0;

  // Grow with the content up to a limit.
  useEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [value]);

  function submit(e?: FormEvent) {
    e?.preventDefault();
    if (canSend) onSubmit();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter adds a line; never send mid-composition (IME input).
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <form className="composer" onSubmit={submit}>
      <label htmlFor="question" className="sr-only">
        Question about the repository
      </label>
      <textarea
        id="question"
        ref={textarea}
        rows={1}
        placeholder={placeholder}
        disabled={disabled}
        value={value}
        maxLength={2000}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <div className="composer-bar">
        <small>
          <kbd>Enter</kbd> to send · <kbd>Shift</kbd>+<kbd>Enter</kbd> for a new line
        </small>
        <button type="submit" disabled={!canSend} aria-label="Send question">
          {pending ? <span className="spinner" aria-hidden="true" /> : "↑"}
        </button>
      </div>
    </form>
  );
}
