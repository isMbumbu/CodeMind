"use client";

import { forwardRef, useEffect, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";

interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  icon: IconName;
  /** Accessible name, also shown as the tooltip. */
  label: string;
  shortcut?: string;
  tooltipSide?: "top" | "bottom" | "left" | "right";
}

/** Icon-only button: always has an accessible name and a tooltip. */
export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { icon, label, shortcut, tooltipSide = "bottom", className = "", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type="button"
      className={`icon-btn ${className}`}
      aria-label={label}
      data-tooltip={shortcut ? `${label}  ${shortcut}` : label}
      data-tooltip-side={tooltipSide}
      {...rest}
    >
      <Icon name={icon} />
    </button>
  );
});

export function CopyButton({ text, label = "Copy", className = "" }: { text: string; label?: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(t);
  }, [copied]);
  return (
    <button
      type="button"
      className={`copy-btn ${className}`}
      aria-label={copied ? "Copied" : label}
      data-tooltip={copied ? "Copied" : label}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => setCopied(true));
      }}
    >
      <Icon name={copied ? "check" : "copy"} size={14} />
    </button>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="kbd">{children}</kbd>;
}

export function Skeleton({ width = "100%", height = 12 }: { width?: string | number; height?: number }) {
  return <span className="skeleton" style={{ width, height }} aria-hidden="true" />;
}

export function StateDot({ state }: { state: "ready" | "indexing" | "failed" | "pending" }) {
  return <span className={`dot dot-${state}`} aria-hidden="true" />;
}
