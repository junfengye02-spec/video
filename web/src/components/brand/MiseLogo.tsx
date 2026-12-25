import type { HTMLAttributes } from "react";

export interface MiseLogoProps extends HTMLAttributes<HTMLSpanElement> {
  compact?: boolean;
}

export function MiseLogo({ className = "", compact = false, ...props }: MiseLogoProps) {
  return (
    <span
      className={`mise-logo ${compact ? "mise-logo-compact" : ""} ${className}`.trim()}
      {...props}
    >
      <span className="mise-logo-mark" aria-hidden="true">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
          <rect x="2.5" y="4.5" width="19" height="15" rx="4.5" fill="currentColor" />
          <rect x="7" y="8.25" width="4.25" height="7.5" rx="1.25" fill="#ffffff" />
          <rect x="12.75" y="8.25" width="4.25" height="7.5" rx="1.25" fill="#93b8f6" />
        </svg>
      </span>
      <span className="mise-logo-wordmark">
        <strong>mise</strong>
        {!compact ? <span>studio</span> : null}
      </span>
    </span>
  );
}
