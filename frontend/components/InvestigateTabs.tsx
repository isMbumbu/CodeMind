"use client";

import { Icon, type IconName } from "./Icon";

export type InvestigateTab = "ask" | "impact" | "trace";

const TABS: { tab: InvestigateTab; label: string; icon: IconName; hint: string }[] = [
  { tab: "ask", label: "Ask", icon: "chat", hint: "Questions answered from the code, with sources" },
  { tab: "impact", label: "Change impact", icon: "impact", hint: "What depends on a function, file or route" },
  { tab: "trace", label: "Flow trace", icon: "graph", hint: "What a function or route runs, end to end" },
];

/** One investigation, three ways to look at it: the capabilities stay, as views of the same thing. */
export function InvestigateTabs({
  active,
  onChange,
}: {
  active: InvestigateTab;
  onChange: (tab: InvestigateTab) => void;
}) {
  return (
    <div className="investigate-tabs" role="tablist" aria-label="Investigate">
      {TABS.map((t) => (
        <button
          key={t.tab}
          type="button"
          role="tab"
          aria-selected={active === t.tab}
          className={active === t.tab ? "active" : ""}
          title={t.hint}
          onClick={() => onChange(t.tab)}
        >
          <Icon name={t.icon} size={13} />
          {t.label}
        </button>
      ))}
    </div>
  );
}
