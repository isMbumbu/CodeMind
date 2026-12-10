"use client";

import { FormEvent, KeyboardEvent, RefObject, useEffect, useRef } from "react";
import { Icon } from "./Icon";
import { Kbd } from "./ui";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  disabled: boolean;
  pending: boolean;
  placeholder: string;
  inputRef?: RefObject<HTMLTextAreaElement | null>;
  context?: string;
}

const MAX_HEIGHT_PX = 220;

export function Composer({ value, onChange, onSubmit, disabled, pending, placeholder, inputRef, context }: Props) {
  const own = useRef<HTMLTextAreaElement>(null);
  const textarea = inputRef ?? own;
  const canSend = !disabled && !pending && value.trim().length > 0;

  // Grow with the content up to a limit.
  useEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT_PX)}px`;
  }, [value, textarea]);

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
    <form className={`composer ${disabled ? "is-disabled" : ""}`} onSubmit={submit}>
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
        {context && (
          <span className="composer-context" title="Answers are grounded in this commit">
            <Icon name="commit" size={12} />
            {context}
          </span>
        )}
        <span className="composer-hint" aria-hidden="true">
          <span>
            <Kbd>↵</Kbd> ask
          </span>
          <span>
            <Kbd>⇧</Kbd>
            <Kbd>↵</Kbd> new line
          </span>
        </span>
        <button type="submit" className="send-btn" disabled={!canSend} aria-label="Send question">
          {pending ? <span className="spinner" aria-hidden="true" /> : <Icon name="send" size={15} />}
        </button>
      </div>
    </form>
  );
}
