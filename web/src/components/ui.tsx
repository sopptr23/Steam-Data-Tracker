// Small building blocks that match the Simple Design System pieces in the Figma file:
// Button, Tag, Tabs, InputField, SearchBox, Card, and the "‹  Groups" back link.
import type { AnchorHTMLAttributes, ButtonHTMLAttributes, KeyboardEvent, ReactNode } from "react";
import { Link } from "react-router-dom";

type Variant = "primary" | "neutral" | "subtle";
type Size = "medium" | "small";

function buttonClass(variant: Variant, size: Size, full?: boolean, extra?: string): string {
  return ["button", `button-${variant}`, size === "small" && "button-small", full && "button-full", extra]
    .filter(Boolean)
    .join(" ");
}

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  full?: boolean;
}

export function Button({ variant = "neutral", size = "medium", full, className, ...rest }: ButtonProps) {
  return <button type="button" className={buttonClass(variant, size, full, className)} {...rest} />;
}

interface ButtonLinkProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  variant?: Variant;
  to?: string;
}

// Looks like a button but goes somewhere: an app page (`to`) or a file download (`href`).
export function ButtonLink({ variant = "neutral", to, href, className, ...rest }: ButtonLinkProps) {
  const classes = buttonClass(variant, "medium", false, className);
  if (to) return <Link to={to} className={classes} {...rest} />;
  return <a href={href} className={classes} {...rest} />;
}

export function Tag({ children }: { children: ReactNode }) {
  return <span className="tag">{children}</span>;
}

export function Tags({ labels }: { labels: string[] }) {
  return (
    <div className="tags">
      {labels.map((label) => (
        <Tag key={label}>{label}</Tag>
      ))}
    </div>
  );
}

interface InputFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}

export function InputField({ label, value, onChange, placeholder }: InputFieldProps) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        className="input"
        value={value}
        placeholder={placeholder}
        maxLength={80}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

const closeIcon = (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
    <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);

interface SearchBoxProps {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label: string;
}

export function SearchBox({ value, onChange, placeholder, label }: SearchBoxProps) {
  return (
    <div className="search">
      <input
        type="search"
        aria-label={label}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
      {value && (
        <button type="button" className="icon-button" aria-label="Clear search" onClick={() => onChange("")}>
          {closeIcon}
        </button>
      )}
    </div>
  );
}

interface CardProps {
  children: ReactNode;
  gap?: 100 | 300 | 400;
  className?: string;
}

export function Card({ children, gap, className }: CardProps) {
  const classes = ["card", gap && `card-gap-${gap}`, className].filter(Boolean).join(" ");
  return <section className={classes}>{children}</section>;
}

// A card's bold title with a gray line under it.
export function CardHead({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div className="card-head">
      <h2 className="body-strong">{title}</h2>
      <p className="small muted">{subtitle}</p>
    </div>
  );
}

// The "‹  Groups" link at the top of a page. Check pages point it at the checks list instead.
export function BackLink({ to = "/", label = "Groups" }: { to?: string; label?: string }) {
  return (
    <Link to={to} className="back-link">
      {`‹  ${label}`}
    </Link>
  );
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <p className="error" role="alert">
      {message}
    </p>
  );
}

export interface TabItem {
  id: string;
  label: string;
  content: ReactNode;
}

interface TabsProps {
  tabs: TabItem[];
  active: string;
  onChange: (id: string) => void;
  label: string;
}

// Tabs that keep every panel on the page (just hidden), so a sorted table stays sorted when you
// switch away and back. Left and right arrow keys move between tabs.
export function Tabs({ tabs, active, onChange, label }: TabsProps) {
  const current = tabs.some((t) => t.id === active) ? active : tabs[0].id;
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    const index = tabs.findIndex((t) => t.id === current);
    const next = tabs[(index + step + tabs.length) % tabs.length];
    onChange(next.id);
    document.getElementById(`tab-${next.id}`)?.focus();
  };
  return (
    <div className="tabs-wrap">
      <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`tab-${t.id}`}
            aria-selected={t.id === current}
            aria-controls={`panel-${t.id}`}
            tabIndex={t.id === current ? 0 : -1}
            className="tab"
            onClick={() => onChange(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tabs.map((t) => (
        <div
          key={t.id}
          role="tabpanel"
          id={`panel-${t.id}`}
          aria-labelledby={`tab-${t.id}`}
          hidden={t.id !== current}
          className="tab-panel"
        >
          {t.content}
        </div>
      ))}
    </div>
  );
}
